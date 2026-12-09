# -*- coding: utf-8 -*-
"""
TWStockPro v2.0 獨立股票查詢系統 + LINE 官方帳號雙向整合伺服器（20萬用戶成長版）
深度融合五大開源專案：
1. Daily Stock Analysis → 台美股多策略評分、4大視角診斷、熱門紅綠燈排行、LINE 自動推播
2. last30days           → 近30天跨平台（HN/Reddit/Polymarket/GitHub）真實社群情緒雷達
3. Auto Ontology        → SQLite 倉儲、語義本體統一口徑 SQL、LINE 用戶專屬雲端自選股
4. Formal Math          → 確定性規則與風報比(R/R)逐行驗真 + Lean 4 證明檔
5. AFFiNE Workspace     → 我的自選股多維體檢表 + 一鍵分享病毒裂變卡片
"""

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote
import requests

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

from stock_analyzer import (
    POPULAR_ALIASES,
    analyze_stock,
    fetch_chart_series,
    get_chinese_name,
    normalize_symbol,
    push_webhook_notification,
)
from tw_chips import get_tw_institutional_chips
from stock_news import fetch_stock_news
from formal_verifier import verify_stock_and_intel
from auto_ontology import AutoOntologyEngine


BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()

SITE_DOMAIN = os.getenv("SITE_DOMAIN", "https://twstockpro.com").rstrip("/")
LINE_OA_ID = os.getenv("LINE_OA_ID", "@779frwak")
LINE_CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET", "")
LINE_CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")

app = FastAPI(title="TWStockPro 股票智能查詢系統 v3.0", version="3.0.0")
ontology_engine = AutoOntologyEngine(BASE_DIR / "data/omni_hub.db", BASE_DIR / "data/ontology.json")

# 高併發記憶體快取（降低上游請求、大幅加速回覆）
_STOCK_CACHE: dict[str, tuple[float, dict]] = {}
_CHART_CACHE: dict[str, tuple[float, dict]] = {}
_HOT_CACHE: tuple[float, list[dict]] | None = None
HOT_SYMBOLS = [
    ("2330.TW", "台積電"),
    ("2317.TW", "鴻海"),
    ("2454.TW", "聯發科"),
    ("0050.TW", "台灣50"),
    ("00878.TW", "國泰高股息"),
    ("NVDA", "輝達"),
    ("AAPL", "蘋果"),
    ("TSLA", "特斯拉"),
]


def _get_stock_cached(raw_symbol: str) -> tuple[dict, dict | None]:
    norm = normalize_symbol(raw_symbol)
    now = time.time()
    cached = _STOCK_CACHE.get(norm)
    if cached and (now - cached[0]) < 120:
        return cached[1]["stock"], cached[1]["verification"]

    stock = analyze_stock(norm)
    if "error" in stock:
        return stock, None
    verify = verify_stock_and_intel([stock], {"items": []}, BASE_DIR / "output/VerifiedBounds.lean")
    ontology_engine.ingest_run([stock], {"query": norm, "items": []}, verify)
    _STOCK_CACHE[norm] = (now, {"stock": stock, "verification": verify})
    return stock, verify


def _get_hot_stocks() -> list[dict]:
    global _HOT_CACHE
    now = time.time()
    if _HOT_CACHE and (now - _HOT_CACHE[0]) < 300:
        return _HOT_CACHE[1]

    def _fetch_one(pair: tuple[str, str]) -> dict | None:
        sym, label = pair
        st, _ = _get_stock_cached(sym)
        if "error" in st:
            return None
        return {
            "symbol": st["symbol"],
            "label": label,
            "close": st["close"],
            "currency": st["currency"],
            "daily_change_pct": st["daily_change_pct"],
            "strategy_score": st["strategy_score"],
            "stance": st["stance"],
            "rsi14": st.get("rsi14"),
            "rr_ratio": st.get("rr_ratio"),
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = [r for r in pool.map(_fetch_one, HOT_SYMBOLS) if r]
    rows.sort(key=lambda x: x["strategy_score"], reverse=True)
    _HOT_CACHE = (now, rows)
    return rows


class PushLinePayload(BaseModel):
    symbol: str


# ========================
# 1. 獨立網頁、Programmatic SEO 個股專頁、Sitemap / Robots / 靜態圖資
# ========================
SEO_STOCK_PAGES = [
    ("2330.TW", "台積電 (2330)"), ("2317.TW", "鴻海 (2317)"), ("2454.TW", "聯發科 (2454)"),
    ("2382.TW", "廣達 (2382)"), ("3231.TW", "緯創 (3231)"), ("2308.TW", "台達電 (2308)"),
    ("2603.TW", "長榮 (2603)"), ("2609.TW", "陽明 (2609)"), ("2881.TW", "富邦金 (2881)"),
    ("2882.TW", "國泰金 (2882)"), ("2891.TW", "中信金 (2891)"), ("2884.TW", "玉山金 (2884)"),
    ("2412.TW", "中華電 (2412)"), ("2303.TW", "聯電 (2303)"), ("3008.TW", "大立光 (3008)"),
    ("3017.TW", "奇鋐 (3017)"), ("2376.TW", "技嘉 (2376)"), ("3661.TW", "世芯-KY (3661)"),
    ("0050.TW", "元大台灣50 (0050)"), ("0056.TW", "元大高股息 (0056)"),
    ("00878.TW", "國泰永續高股息 (00878)"), ("00919.TW", "群益台灣精選高息 (00919)"),
    ("00929.TW", "復華台灣科技優息 (00929)"), ("^TWII", "台灣加權指數大盤"),
    ("NVDA", "輝達 NVIDIA (NVDA)"), ("AAPL", "蘋果 Apple (AAPL)"), ("TSLA", "特斯拉 Tesla (TSLA)"),
    ("MSFT", "微軟 Microsoft (MSFT)"), ("GOOGL", "谷歌 Alphabet (GOOGL)"), ("AMZN", "亞馬遜 Amazon (AMZN)"),
    ("META", "Meta (META)"), ("AMD", "超微 AMD (AMD)"), ("TSM", "台積電 ADR (TSM)"),
    ("AVGO", "博通 Broadcom (AVGO)"), ("BTC-USD", "比特幣 Bitcoin (BTC)"),
]
SEO_NAME_MAP = {sym: name for sym, name in SEO_STOCK_PAGES}


def _static_asset_path(filename: str) -> Path:
    p1 = BASE_DIR / "static" / filename
    return p1 if p1.exists() else BASE_DIR / filename


def _render_seo_html(symbol: str | None = None) -> HTMLResponse:
    raw_html = _static_asset_path("index.html").read_text(encoding="utf-8")
    if not symbol:
        return HTMLResponse(content=raw_html)

    norm = normalize_symbol(symbol)
    disp = SEO_NAME_MAP.get(norm, norm)
    page_url = f"{SITE_DOMAIN}/stock/{quote(norm)}"
    title = f"{disp} 即時股價走勢、AI 多策略診斷與支撐壓力分析｜TWStockPro 股票智能"
    desc = (
        f"免費查詢 {disp} 即時股價走勢圖（支援1天至5年互動拖拉）、20日支撐壓力區間、MA5/MA20/MA60均線、"
        f"RSI、MACD與四大策略視角診斷，並支援 LINE 官方帳號 @779frwak 即時查詢。"
    )
    breadcrumb_ld = json.dumps({
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "TWStockPro 股票智能", "item": f"{SITE_DOMAIN}/"},
            {"@type": "ListItem", "position": 2, "name": "台美股個股診斷", "item": f"{SITE_DOMAIN}/stock/2330.TW"},
            {"@type": "ListItem", "position": 3, "name": disp, "item": page_url},
        ],
    }, ensure_ascii=False)

    out = re.sub(r"<title>.*?</title>", f"<title>{html.escape(title)}</title>", raw_html, count=1, flags=re.S)
    out = re.sub(
        r'<meta name="description" content=".*?"\s*/?>',
        f'<meta name="description" content="{html.escape(desc)}" />',
        out, count=1, flags=re.S,
    )
    out = re.sub(
        r'<link rel="canonical" href=".*?"\s*/?>',
        f'<link rel="canonical" href="{page_url}" />',
        out, count=1, flags=re.S,
    )
    out = re.sub(
        r'<meta property="og:title" content=".*?"\s*/?>',
        f'<meta property="og:title" content="{html.escape(title)}" />',
        out, count=1, flags=re.S,
    )
    out = re.sub(
        r'<meta property="og:description" content=".*?"\s*/?>',
        f'<meta property="og:description" content="{html.escape(desc)}" />',
        out, count=1, flags=re.S,
    )
    out = re.sub(
        r'<meta property="og:url" content=".*?"\s*/?>',
        f'<meta property="og:url" content="{page_url}" />',
        out, count=1, flags=re.S,
    )
    inject = f'<script type="application/ld+json">{breadcrumb_ld}</script><script>window.__INIT_SYMBOL__={json.dumps(norm)};</script></head>'
    out = out.replace("</head>", inject, 1)
    return HTMLResponse(content=out)


@app.get("/", response_class=HTMLResponse)
def serve_home():
    return _render_seo_html(None)


@app.get("/stock/{symbol:path}", response_class=HTMLResponse)
def serve_stock_page(symbol: str):
    return _render_seo_html(symbol)


@app.get("/favicon.png")
@app.get("/favicon.ico")
def serve_favicon():
    return FileResponse(_static_asset_path("favicon.png"), media_type="image/png")


@app.get("/og-cover.png")
def serve_og_cover():
    return FileResponse(_static_asset_path("og-cover.png"), media_type="image/png")


@app.get("/robots.txt", response_class=PlainTextResponse)
def serve_robots():
    return f"User-agent: *\nAllow: /\n\nSitemap: {SITE_DOMAIN}/sitemap.xml\n"


@app.get("/sitemap.xml")
def serve_sitemap():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    urls = [
        (f"{SITE_DOMAIN}/", "1.0", "hourly"),
        (f"{SITE_DOMAIN}/privacy", "0.3", "monthly"),
        (f"{SITE_DOMAIN}/terms", "0.3", "monthly"),
    ]
    for sym, _ in SEO_STOCK_PAGES:
        urls.append((f"{SITE_DOMAIN}/stock/{quote(sym)}", "0.9", "daily"))
    xml_items = "\n".join(
        f"  <url><loc>{loc}</loc><lastmod>{today}</lastmod><changefreq>{freq}</changefreq><priority>{prio}</priority></url>"
        for loc, prio, freq in urls
    )
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{xml_items}\n</urlset>\n'
    return Response(content=xml, media_type="application/xml")


@app.get("/health")
def health_check():
    return {"status": "ok", "version": "7.2.0", "site": SITE_DOMAIN, "line_configured": bool(LINE_CHANNEL_ACCESS_TOKEN)}


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page():
    return """<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="UTF-8"><title>隱私權政策｜TWStockPro 股票智能</title>
    <style>body{font-family:"Microsoft JhengHei",sans-serif;max-width:780px;margin:40px auto;padding:0 20px;line-height:1.8;background:#0b1120;color:#e2e8f0;}a{color:#38bdf8;}</style></head>
    <body><h1>隱私權政策（Privacy Policy）</h1>
    <p>TWStockPro 股票智能（以下稱本服務，網址 https://twstockpro.com 及對應 LINE 官方帳號「股票智能」）重視您的個人資料保護。</p>
    <ul><li>本服務僅於您主動查詢股票代碼或設定個人自選股時，儲存必要之代碼清單與查詢紀錄，不會收集或販售您的敏感財務個資。</li>
    <li>所有公開市場行情與社群輿情皆取自公開資料來源，僅作學習與技術研究用途。</li></ul>
    <p><a href="/">← 返回 TWStockPro 首頁</a></p></body></html>"""


@app.get("/terms", response_class=HTMLResponse)
def terms_page():
    return """<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="UTF-8"><title>服務條款與免責聲明｜TWStockPro 股票智能</title>
    <style>body{font-family:"Microsoft JhengHei",sans-serif;max-width:780px;margin:40px auto;padding:0 20px;line-height:1.8;background:#0b1120;color:#e2e8f0;}a{color:#38bdf8;}</style></head>
    <body><h1>服務條款與免責聲明（Terms of Service）</h1>
    <p>本網站（https://twstockpro.com）與「股票智能」LINE 官方帳號提供之股價行情、技術指標、社群輿情與形式化驗真數據，均僅供技術研究與資訊參考，<strong>不構成任何投資買賣建議或收益保證</strong>。</p>
    <p>金融市場具波動風險，使用者應自行獨立判斷並承擔投資決策風險。</p>
    <p><a href="/">← 返回 TWStockPro 首頁</a></p></body></html>"""


# ========================
# 2. 股票查詢 / 熱門排行 / 社群情報 / 本體 SQL / LINE 推播 API
# ========================
@app.get("/api/stock")
def api_stock(symbol: str = Query("2330", description="台股中文名稱或代碼（如 台積電、2330、00878、NVDA）")):
    stock, verify = _get_stock_cached(symbol)
    if "error" in stock:
        return JSONResponse(status_code=400, content=stock)
    chips = get_tw_institutional_chips(stock["symbol"])
    news_kw = stock.get("short_name") or stock["symbol"]
    news = fetch_stock_news(news_kw, limit=5)
    return {"stock": stock, "verification": verify, "chips": chips, "news": news}


@app.get("/api/chart")
def api_chart(
    symbol: str = Query("2330", description="股票代碼或中文名稱"),
    range: str = Query("1d", description="時間區間：1d, 5d, 1mo, 6mo, ytd, 1y, 5y, max"),
):
    norm = normalize_symbol(symbol)
    rk = (range or "1d").lower()
    cache_key = f"{norm}:{rk}"
    now = time.time()
    cached = _CHART_CACHE.get(cache_key)
    if cached and (now - cached[0]) < 60:
        return cached[1]
    data = fetch_chart_series(norm, rk)
    if "error" in data:
        return JSONResponse(status_code=400, content=data)
    _CHART_CACHE[cache_key] = (now, data)
    return data


@app.get("/api/hot")
def api_hot():
    return {"items": _get_hot_stocks()}


@app.get("/api/ontology")
def api_ontology(metric: str = Query("latest_stock_scores")):
    return ontology_engine.query_metric(metric)


@app.post("/api/push-line")
def api_push_line(payload: PushLinePayload):
    stock, _ = _get_stock_cached(payload.symbol)
    if "error" in stock:
        raise HTTPException(status_code=400, detail=stock["error"])

    arrow = "🔺" if stock["daily_change_pct"] >= 0 else "🔻"
    body = (
        f"🔹 {stock['symbol']}（{stock['trade_date']}）\n"
        f"收盤：{stock['close']} {stock['currency']} {arrow}{stock['daily_change_pct']:+.2f}%\n"
        f"綜合評分：{stock['strategy_score']} 分｜{stock['stance']}\n"
        f"MA5 / MA20 / MA60：{stock['ma5']} / {stock['ma20']} / {stock['ma60']}\n"
        f"RSI(14)：{stock['rsi14']}｜風報比(R/R)：{stock.get('rr_ratio', '-')}\n"
        f"20日支撐 / 壓力：{stock['support_20d']} / {stock['resistance_20d']}\n"
        + (f"⚠️ 警報：{'；'.join(stock['alerts'])}\n" if stock.get("alerts") else "")
        + f"\n🌐 完整60日互動圖表：{SITE_DOMAIN}/?symbol={stock['symbol']}\n"
        "※ 僅供技術研究參考，非投資建議。"
    )
    res = push_webhook_notification(f"📈 TWStockPro 個股快訊：{stock['symbol']}", body)
    return {"symbol": stock["symbol"], "push_result": res}


# ========================
# 3. LINE 官方帳號雙向 Webhook（高留存＋病毒裂變版）
# ========================
def _verify_line_signature(body_bytes: bytes, signature: str | None) -> bool:
    if not LINE_CHANNEL_SECRET or not signature:
        return False
    digest = hmac.new(LINE_CHANNEL_SECRET.encode("utf-8"), body_bytes, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("utf-8")
    return hmac.compare_digest(expected, signature)


def _reply_line_messages(reply_token: str, messages: list[dict]) -> None:
    if not LINE_CHANNEL_ACCESS_TOKEN:
        return
    requests.post(
        "https://api.line.me/v2/bot/message/reply",
        headers={
            "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}",
            "Content-Type": "application/json",
        },
        json={"replyToken": reply_token, "messages": messages},
        timeout=10,
    )


def _human_stance(score: int) -> tuple[str, str]:
    if score >= 68:
        return "🟢 偏多強勢", "#16A34A"
    if score <= 38:
        return "🔴 偏弱觀望", "#DC2626"
    return "🟡 區間整理", "#D97706"


def _human_tip(stock: dict) -> str:
    ma5, ma20, ma60 = stock.get("ma5"), stock.get("ma20"), stock.get("ma60")
    close = stock["close"]
    rsi = stock.get("rsi14") or 50
    vol = stock.get("vol_annual_pct") or 0
    tips = []
    if ma60 and close > ma60:
        tips.append("股價站穩季線上方，中線走勢相對穩健")
    elif ma60:
        tips.append("股價目前在季線下方，反彈先看壓力位")
    if rsi >= 70:
        tips.append("短線漲幅偏熱，別急著追高")
    elif rsi <= 30:
        tips.append("短線跌幅較深，可留意止跌訊號")
    elif ma5 and ma20 and ma5 > ma20:
        tips.append("短線均線翻揚，動能還不錯")
    else:
        tips.append("短線還在整理，先觀察支撐守不守得住")
    if vol >= 45:
        tips.append("近期震盪較大，記得控制倉位")
    return "；".join(tips[:2]) + "。"


def _kv_row(label: str, value: str, val_color: str = "#0F172A") -> dict:
    return {
        "type": "box",
        "layout": "horizontal",
        "contents": [
            {"type": "text", "text": label, "size": "sm", "color": "#64748B", "flex": 4},
            {"type": "text", "text": value, "size": "sm", "color": val_color, "weight": "bold", "align": "end", "flex": 5},
        ],
    }


def _quick_reply_bar() -> dict:
    return {
        "items": [
            {"type": "action", "action": {"type": "message", "label": "🔥 熱門排行", "text": "熱門"}},
            {"type": "action", "action": {"type": "message", "label": "🇹🇼 台股大盤", "text": "大盤"}},
            {"type": "action", "action": {"type": "message", "label": "⭐ 我的自選", "text": "自選"}},
            {"type": "action", "action": {"type": "message", "label": "🔔 我的提醒", "text": "我的提醒"}},
            {"type": "action", "action": {"type": "message", "label": "📈 台積電", "text": "台積電"}},
        ]
    }


def _build_stock_flex(stock: dict, verify: dict | None = None, in_watchlist: bool = False) -> dict:
    chg = stock["daily_change_pct"]
    chg_color = "#F87171" if chg >= 0 else "#4ADE80"
    chg_arrow = "▲ +" if chg >= 0 else "▼ "
    stance_label, stance_color = _human_stance(stock["strategy_score"])
    disp_name = SEO_NAME_MAP.get(stock["symbol"], stock.get("short_name") or stock["symbol"])
    rsi_val = stock.get("rsi14")
    rsi_tag = "偏熱" if (rsi_val and rsi_val >= 70) else ("偏冷" if (rsi_val and rsi_val <= 30) else "中性")
    tip_text = _human_tip(stock)
    stock_url = f"{SITE_DOMAIN}/stock/{quote(stock['symbol'])}"

    share_msg = (
        f"幫你查了一下 {disp_name} 📈\n"
        f"最新收盤：{stock['close']} {stock['currency']}（{chg_arrow}{abs(chg)}%）\n"
        f"盤面狀態：{stance_label}\n"
        f"近期支撐 {stock['support_20d']} ／ 壓力 {stock['resistance_20d']}\n"
        f"點這裡看完整走勢圖 👉 {stock_url}"
    )
    share_uri = f"https://line.me/R/msg/text/?{quote(share_msg)}"
    wl_btn = (
        {"type": "button", "style": "secondary", "height": "sm", "action": {"type": "message", "label": "🗑️ 移除自選", "text": f"刪自選 {stock['symbol']}"}}
        if in_watchlist else
        {"type": "button", "style": "secondary", "height": "sm", "action": {"type": "message", "label": "⭐ 加入自選", "text": f"加自選 {stock['symbol']}"}}
    )

    kd_str = f"K {stock.get('k9')} / D {stock.get('d9')}（{stock.get('kd_status')}）" if stock.get("k9") is not None else "-"
    body_rows = [
        _kv_row("近期支撐", f"{stock['support_20d']}", "#16A34A"),
        _kv_row("近期壓力", f"{stock['resistance_20d']}", "#DC2626"),
        {"type": "separator", "margin": "md"},
        _kv_row("5日 / 月線 / 季線", f"{stock['ma5'] or '-'} / {stock['ma20'] or '-'} / {stock['ma60'] or '-'}"),
        _kv_row("KD(9,3,3)", kd_str),
        _kv_row("RSI 強弱", f"{rsi_val or '-'}（{rsi_tag}）"),
    ]
    if stock.get("dividend_yield_pct") and stock["dividend_yield_pct"] > 0:
        body_rows.append(_kv_row("預估殖利率", f"{stock['dividend_yield_pct']}%（年配 {stock['annual_dividend']}）", "#D97706"))

    chips = get_tw_institutional_chips(stock["symbol"])
    if chips:
        f_lot, t_lot = chips["foreign_lots"], chips["trust_lots"]
        f_txt = f"+{f_lot:,}" if f_lot >= 0 else f"{f_lot:,}"
        t_txt = f"+{t_lot:,}" if t_lot >= 0 else f"{t_lot:,}"
        body_rows.append({"type": "separator", "margin": "md"})
        body_rows.append(_kv_row(f"外資 ({chips['date'][5:]})", f"{f_txt} 張", "#DC2626" if f_lot >= 0 else "#16A34A"))
        body_rows.append(_kv_row(f"投信 ({chips['date'][5:]})", f"{t_txt} 張", "#DC2626" if t_lot >= 0 else "#16A34A"))

    body_rows.extend([
        {"type": "separator", "margin": "md"},
        {
            "type": "box",
            "layout": "vertical",
            "margin": "md",
            "backgroundColor": "#F8FAFC",
            "cornerRadius": "8px",
            "paddingAll": "12px",
            "contents": [
                {"type": "text", "text": "💬 盤面小提醒", "size": "xs", "weight": "bold", "color": "#0F172A"},
                {"type": "text", "text": tip_text, "size": "xs", "color": "#475569", "wrap": True, "margin": "xs"},
                {"type": "text", "text": f"🔔 傳「提醒 {stock['symbol'].replace('.TW','')} 目標價」可設到價通知", "size": "xxs", "color": "#64748B", "margin": "sm"},
            ],
        },
        {"type": "text", "text": f"資料日期：{stock['trade_date']}｜僅供研究參考", "size": "xxs", "color": "#94A3B8", "margin": "md", "align": "center"},
    ])

    return {
        "type": "flex",
        "altText": f"{disp_name} 收盤 {stock['close']}（{chg_arrow}{abs(chg)}%）",
        "quickReply": _quick_reply_bar(),
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "paddingAll": "18px",
                "contents": [
                    {"type": "text", "text": disp_name, "color": "#94A3B8", "size": "sm", "weight": "bold"},
                    {
                        "type": "box",
                        "layout": "baseline",
                        "margin": "sm",
                        "contents": [
                            {"type": "text", "text": f"{stock['close']}", "color": "#FFFFFF", "size": "xxl", "weight": "bold", "flex": 0},
                            {"type": "text", "text": f" {stock['currency']}", "color": "#94A3B8", "size": "sm", "margin": "xs", "flex": 0},
                        ],
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "margin": "sm",
                        "contents": [
                            {"type": "text", "text": f"{chg_arrow}{abs(chg)}%", "color": chg_color, "size": "sm", "weight": "bold", "flex": 1},
                            {"type": "text", "text": stance_label, "color": "#FFFFFF", "size": "xs", "weight": "bold", "align": "end", "flex": 1},
                        ],
                    },
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "18px",
                "contents": body_rows,
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "14px",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#2563EB",
                        "height": "sm",
                        "action": {"type": "uri", "label": "📈 看互動走勢圖（1天～5年）", "uri": stock_url},
                    },
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [
                            wl_btn,
                            {
                                "type": "button",
                                "style": "secondary",
                                "height": "sm",
                                "action": {"type": "uri", "label": "📤 分享股友", "uri": share_uri},
                            },
                        ],
                    },
                ],
            },
        },
    }


def _build_list_flex(title: str, subtitle: str, items: list[dict], footer_label: str, footer_uri: str, removable: bool = False) -> dict:
    rows = []
    for it in items[:8]:
        lamp = "🟢" if it["strategy_score"] >= 68 else ("🔴" if it["strategy_score"] <= 38 else "🟡")
        chg = it["daily_change_pct"]
        chg_col = "#DC2626" if chg >= 0 else "#16A34A"
        sign = "+" if chg >= 0 else ""
        label = it.get("label") or SEO_NAME_MAP.get(it["symbol"], it["symbol"])
        row_contents = [
            {"type": "text", "text": f"{lamp} {label}", "size": "sm", "weight": "bold", "color": "#0F172A", "flex": 5, "action": {"type": "message", "label": label[:18], "text": it["symbol"]}},
            {"type": "text", "text": f"{it['close']}", "size": "sm", "weight": "bold", "color": "#334155", "align": "end", "flex": 3, "action": {"type": "message", "label": label[:18], "text": it["symbol"]}},
            {"type": "text", "text": f"{sign}{chg}%", "size": "sm", "weight": "bold", "color": chg_col, "align": "end", "flex": 3, "action": {"type": "message", "label": label[:18], "text": it["symbol"]}},
        ]
        if removable:
            row_contents.append({
                "type": "text",
                "text": "✕",
                "size": "sm",
                "weight": "bold",
                "color": "#94A3B8",
                "align": "end",
                "flex": 1,
                "action": {"type": "message", "label": "移除", "text": f"刪自選 {it['symbol']}"},
            })
        rows.append({
            "type": "box",
            "layout": "horizontal",
            "paddingTop": "9px",
            "paddingBottom": "9px",
            "contents": row_contents,
        })
        rows.append({"type": "separator", "color": "#F1F5F9"})

    if rows:
        rows.pop()

    return {
        "type": "flex",
        "altText": title,
        "quickReply": _quick_reply_bar(),
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "paddingAll": "16px",
                "contents": [
                    {"type": "text", "text": title, "color": "#FFFFFF", "size": "md", "weight": "bold"},
                    {"type": "text", "text": subtitle, "color": "#94A3B8", "size": "xs", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "14px",
                "contents": rows or [{"type": "text", "text": "目前暫無資料", "size": "sm", "color": "#64748B"}],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "12px",
                "contents": [
                    {"type": "button", "style": "primary", "color": "#2563EB", "height": "sm", "action": {"type": "uri", "label": footer_label, "uri": footer_uri}}
                ],
            },
        },
    }


def _extract_symbol_from_text(text: str) -> str | None:
    cleaned = text.strip().replace("查", "").replace("股價", "").strip()
    if cleaned in POPULAR_ALIASES or cleaned.upper() in POPULAR_ALIASES:
        return cleaned
    upper = cleaned.upper()
    m = re.match(r"^(\^?[A-Z0-9]{1,6}(?:[\.\-][A-Z0-9]{1,4})?)$", upper)
    return m.group(1) if m else None


def _build_guide_flex(is_welcome: bool = False) -> dict:
    head_title = "👋 歡迎加入 TWStockPro！" if is_welcome else "📖 功能與關鍵字一覽"
    head_sub = "免費台美股看盤小幫手，3秒馬上上手" if is_welcome else "直接打下面關鍵字，或點按鈕馬上試"

    def _feat(icon_title: str, desc: str) -> dict:
        return {
            "type": "box",
            "layout": "vertical",
            "margin": "md",
            "contents": [
                {"type": "text", "text": icon_title, "size": "sm", "weight": "bold", "color": "#0F172A"},
                {"type": "text", "text": desc, "size": "xs", "color": "#475569", "wrap": True, "margin": "xs"},
            ],
        }

    return {
        "type": "flex",
        "altText": "TWStockPro 功能與關鍵字教學",
        "quickReply": _quick_reply_bar(),
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "paddingAll": "18px",
                "contents": [
                    {"type": "text", "text": head_title, "color": "#FFFFFF", "size": "lg", "weight": "bold"},
                    {"type": "text", "text": head_sub, "color": "#94A3B8", "size": "xs", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "paddingAll": "16px",
                "contents": [
                    _feat("1️⃣ 查個股（含三大法人・KD・殖利率）", "直接打中文股名或代碼就好\n👉 例如：台積電、00878、輝達、NVDA"),
                    {"type": "separator", "margin": "md", "color": "#F1F5F9"},
                    _feat("2️⃣ 盤中到價提醒（免費自動通知）", "打「提醒 股名 目標價」系統幫你盯盤\n👉 例如：提醒 台積電 2100\n👉 查清單打：我的提醒"),
                    {"type": "separator", "margin": "md", "color": "#F1F5F9"},
                    _feat("3️⃣ 查個股最新財經新聞", "想看今天為什麼漲跌，直接問新聞\n👉 例如：新聞 台積電、新聞 輝達"),
                    {"type": "separator", "margin": "md", "color": "#F1F5F9"},
                    _feat("4️⃣ 我的雲端自選股體檢", "查完股票點「⭐ 加入自選」就能收藏\n👉 查清單打：自選（點 ✕ 可移除）"),
                    {"type": "separator", "margin": "md", "color": "#F1F5F9"},
                    _feat("5️⃣ 熱門多空排行 ＆ 台股大盤", "👉 輸入「熱門」或「大盤」馬上查看"),
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "14px",
                "contents": [
                    {
                        "type": "box",
                        "layout": "horizontal",
                        "spacing": "sm",
                        "contents": [
                            {"type": "button", "style": "primary", "color": "#2563EB", "height": "sm", "action": {"type": "message", "label": "📈 試查台積電", "text": "台積電"}},
                            {"type": "button", "style": "secondary", "height": "sm", "action": {"type": "message", "label": "🔥 看熱門排行", "text": "熱門"}},
                        ],
                    },
                    {"type": "button", "style": "secondary", "height": "sm", "action": {"type": "uri", "label": "🌐 開啟 K 棒走勢與存股計算網站", "uri": SITE_DOMAIN}},
                ],
            },
        },
    }


@app.post("/line/webhook")
async def line_webhook(request: Request, x_line_signature: str | None = Header(default=None)):
    body = await request.body()
    if LINE_CHANNEL_SECRET and not _verify_line_signature(body, x_line_signature):
        raise HTTPException(status_code=400, detail="Invalid LINE signature")

    payload = json.loads(body.decode("utf-8"))
    for event in payload.get("events", []):
        ev_type = event.get("type")
        reply_token = event.get("replyToken")

        # 新好友加入瞬間自動送出「3秒上手互動指南」卡片
        if ev_type == "follow" and reply_token:
            _reply_line_messages(reply_token, [_build_guide_flex(is_welcome=True)])
            continue

        if ev_type != "message":
            continue
        msg = event.get("message", {})
        if msg.get("type") != "text":
            continue

        user_id = event.get("source", {}).get("userId", "anonymous")
        user_text = (msg.get("text") or "").strip()

        # 1. 說明 / 功能 / 關鍵字查詢（直接回傳互動教學 Flex 卡片）
        if user_text.lower() in {"help", "說明", "教學", "使用教學", "功能", "關鍵字", "怎麼用", "選單", "指令", "嗨", "你好", "hi", "hello"}:
            _reply_line_messages(reply_token, [_build_guide_flex(is_welcome=False)])
            continue

        # 2. 熱門多空紅綠燈排行（升級為可點擊 Flex 卡片）
        if user_text in {"熱門", "排行", "排行榜", "熱門股"}:
            hot = _get_hot_stocks()
            _reply_line_messages(reply_token, [
                _build_list_flex(
                    "🔥 熱門台美股多空排行",
                    "點任一檔直接看詳細支撐與壓力",
                    hot,
                    "🌐 開啟完整互動網站",
                    SITE_DOMAIN,
                )
            ])
            continue

        # 3. 雲端自選股：加自選 / 刪自選 / 自選一鍵體檢
        if user_text.startswith("加自選"):
            target = user_text[3:].strip()
            if not target:
                _reply_line_messages(reply_token, [{
                    "type": "text",
                    "quickReply": _quick_reply_bar(),
                    "text": "想把哪一檔加進自選呢？\n直接傳「加自選 台積電」或\n「加自選 00878」就可以囉！",
                }])
                continue
            norm = normalize_symbol(target)
            disp = SEO_NAME_MAP.get(norm, norm)
            wl = ontology_engine.add_watchlist(user_id, norm)
            _reply_line_messages(reply_token, [{
                "type": "text",
                "quickReply": _quick_reply_bar(),
                "text": (
                    f"⭐ 已經幫你把 {disp}\n"
                    f"加進自選股囉！\n\n"
                    f"目前共追蹤 {len(wl)} 檔：\n"
                    f"{'、'.join(wl)}\n\n"
                    "隨時點下面「⭐ 我的自選」\n"
                    "就能一次幫你全部檢查一遍！"
                ),
            }])
            continue

        if user_text.startswith("刪自選"):
            target = user_text[3:].strip()
            norm = normalize_symbol(target)
            wl = ontology_engine.remove_watchlist(user_id, norm)
            _reply_line_messages(reply_token, [{
                "type": "text",
                "quickReply": _quick_reply_bar(),
                "text": (
                    f"👌 已幫你把 {norm} 移除囉！\n"
                    f"目前追蹤：{'、'.join(wl) if wl else '還沒加入任何股票'}"
                ),
            }])
            continue

        if user_text in {"自選", "自選股", "我的自選", "體檢"}:
            wl = ontology_engine.get_watchlist(user_id)
            if not wl:
                _reply_line_messages(reply_token, [{
                    "type": "text",
                    "quickReply": _quick_reply_bar(),
                    "text": (
                        "你的自選股目前還是空的喔！\n\n"
                        "先隨便查一檔股票（像「台積電」），\n"
                        "點卡片下方的「⭐ 加入自選」\n"
                        "就能一鍵收進來了！"
                    ),
                }])
                continue
            rows = []
            for sym in wl[:8]:
                st, _ = _get_stock_cached(sym)
                if "error" not in st:
                    rows.append({
                        "symbol": st["symbol"],
                        "label": SEO_NAME_MAP.get(st["symbol"], st["symbol"]),
                        "close": st["close"],
                        "daily_change_pct": st["daily_change_pct"],
                        "strategy_score": st["strategy_score"],
                    })
            _reply_line_messages(reply_token, [
                _build_list_flex(
                    "⭐ 我的自選股體檢",
                    "點股名看詳情｜點右側 ✕ 直接移除",
                    rows,
                    "🌐 到網站看完整走勢圖",
                    SITE_DOMAIN,
                    removable=True,
                )
            ])
            continue

        # 4. 個人到價提醒（提醒 2330 2100 / 我的提醒 / 取消提醒 ID）
        if user_text in {"我的提醒", "提醒清單", "到價提醒"}:
            als = ontology_engine.get_user_alerts(user_id)
            if not als:
                _reply_line_messages(reply_token, [{
                    "type": "text",
                    "quickReply": _quick_reply_bar(),
                    "text": (
                        "你目前還沒有設定到價提醒喔！\n\n"
                        "想盯哪一檔，直接這樣打：\n"
                        "👉 提醒 台積電 2100\n"
                        "👉 提醒 00878 23\n\n"
                        "一到價系統就會主動叮咚通知你！"
                    ),
                }])
                continue
            al_rows = []
            for a in als[:8]:
                zh = get_chinese_name(a["symbol"], fallback=a["symbol"])
                d_txt = "漲破" if a["direction"] == "above" else "跌破"
                al_rows.append({
                    "type": "box",
                    "layout": "horizontal",
                    "paddingTop": "8px",
                    "paddingBottom": "8px",
                    "contents": [
                        {"type": "text", "text": f"🔔 {zh}", "size": "sm", "weight": "bold", "color": "#0F172A", "flex": 4},
                        {"type": "text", "text": f"{d_txt} {a['target_price']}", "size": "sm", "weight": "bold", "color": "#2563EB", "align": "end", "flex": 4},
                        {"type": "text", "text": "✕", "size": "sm", "weight": "bold", "color": "#94A3B8", "align": "end", "flex": 1, "action": {"type": "message", "label": "取消", "text": f"取消提醒 {a['id']}"}},
                    ],
                })
                al_rows.append({"type": "separator", "color": "#F1F5F9"})
            if al_rows:
                al_rows.pop()
            _reply_line_messages(reply_token, [{
                "type": "flex",
                "altText": "🔔 我的到價提醒清單",
                "quickReply": _quick_reply_bar(),
                "contents": {
                    "type": "bubble",
                    "header": {"type": "box", "layout": "vertical", "backgroundColor": "#0F172A", "paddingAll": "16px", "contents": [
                        {"type": "text", "text": "🔔 我的到價提醒", "color": "#FFFFFF", "size": "md", "weight": "bold"},
                        {"type": "text", "text": "盤中每5分鐘自動巡檢｜點 ✕ 取消", "color": "#94A3B8", "size": "xs", "margin": "xs"},
                    ]},
                    "body": {"type": "box", "layout": "vertical", "paddingAll": "14px", "contents": al_rows},
                },
            }])
            continue

        if user_text.startswith("取消提醒"):
            m_id = re.search(r"(\d+)", user_text)
            if m_id and ontology_engine.delete_alert(user_id, int(m_id.group(1))):
                _reply_line_messages(reply_token, [{"type": "text", "quickReply": _quick_reply_bar(), "text": "👌 已幫你取消這筆到價提醒囉！"}])
            else:
                _reply_line_messages(reply_token, [{"type": "text", "quickReply": _quick_reply_bar(), "text": "找不到這筆提醒，點「🔔 我的提醒」查看目前清單。"}])
            continue

        if user_text.startswith("提醒"):
            parts = user_text[2:].strip().split()
            if len(parts) < 2:
                _reply_line_messages(reply_token, [{
                    "type": "text",
                    "quickReply": _quick_reply_bar(),
                    "text": "格式像這樣喔：\n👉 提醒 台積電 2100\n👉 提醒 00878 23",
                }])
                continue
            try:
                target_val = float(parts[-1])
                sym_raw = "".join(parts[:-1])
                st, _ = _get_stock_cached(sym_raw)
                if "error" in st:
                    _reply_line_messages(reply_token, [{"type": "text", "quickReply": _quick_reply_bar(), "text": f"找不到「{sym_raw}」，請確認股名或代碼喔！"}])
                    continue
                cur_p = float(st["close"])
                direction = "above" if target_val >= cur_p else "below"
                dir_txt = "漲破" if direction == "above" else "跌破"
                ontology_engine.add_alert(user_id, st["symbol"], target_val, direction)
                zh = st.get("short_name") or st["symbol"]
                _reply_line_messages(reply_token, [{
                    "type": "text",
                    "quickReply": _quick_reply_bar(),
                    "text": (
                        f"🔔 設定成功！\n\n"
                        f"標的：{zh}（{st['symbol']}）\n"
                        f"目前價：{cur_p}\n"
                        f"觸發條件：{dir_txt} {target_val}\n\n"
                        "盤中一到價我就馬上通知你！"
                    ),
                }])
            except Exception:
                _reply_line_messages(reply_token, [{"type": "text", "quickReply": _quick_reply_bar(), "text": "價格格式不正確喔！請輸入例如：提醒 2330 2100"}])
            continue

        # 5. 個股最新中文財經新聞
        if user_text.startswith("新聞"):
            kw = user_text[2:].strip() or "台股"
            norm_kw = normalize_symbol(kw)
            zh_kw = get_chinese_name(norm_kw, fallback=kw)
            news_items = fetch_stock_news(zh_kw, limit=5)
            if not news_items:
                reply_txt = f"暫時沒有「{zh_kw}」的新新聞，晚點再查查看喔！"
            else:
                lines = [f"📰 {zh_kw} 最新重點新聞：\n"]
                for i, n in enumerate(news_items, start=1):
                    lines.append(f"{i}. {n['title'][:44]}\n   ({n['source']} {n['published']})\n   {n['url']}")
                reply_txt = "\n\n".join(lines)
            _reply_line_messages(reply_token, [{"type": "text", "quickReply": _quick_reply_bar(), "text": reply_txt}])
            continue

        # 5. 個股查詢（支援中文名與代碼）
        sym = _extract_symbol_from_text(user_text)
        if sym:
            stock, verify = _get_stock_cached(sym)
            if "error" in stock or not verify:
                _reply_line_messages(reply_token, [{
                    "type": "text",
                    "quickReply": _quick_reply_bar(),
                    "text": f"哎呀，找不到「{sym}」這檔股票耶 😅\n可以試試看打「台積電」、「00878」或「NVDA」喔！",
                }])
            else:
                user_wl = ontology_engine.get_watchlist(user_id)
                _reply_line_messages(reply_token, [_build_stock_flex(stock, verify, in_watchlist=(stock["symbol"] in user_wl))])
        else:
            _reply_line_messages(reply_token, [_build_guide_flex(is_welcome=False)])

    return {"status": "ok"}


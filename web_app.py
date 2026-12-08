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
    normalize_symbol,
    push_webhook_notification,
)
from intel_last30days import gather_last30days_intel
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
    return {"status": "ok", "version": "5.0.0", "site": SITE_DOMAIN, "line_configured": bool(LINE_CHANNEL_ACCESS_TOKEN)}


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
    return {"stock": stock, "verification": verify}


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


@app.get("/api/intel")
def api_intel(topic: str = Query("AI Agent"), days: int = Query(30, ge=1, le=90)):
    return gather_last30days_intel(topic, days=days)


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


def _build_stock_flex(stock: dict, verify: dict) -> dict:
    chg = stock["daily_change_pct"]
    chg_color = "#22C55E" if chg >= 0 else "#EF4444"
    chg_prefix = "+" if chg >= 0 else ""
    badge_color = "#22C55E" if stock["strategy_score"] >= 68 else ("#EF4444" if stock["strategy_score"] <= 38 else "#F59E0B")
    alerts_text = "；".join(stock["alerts"]) if stock.get("alerts") else "目前無重大異常波動警報"

    share_msg = (
        f"📈 我用 TWStockPro 股票智能查了 {stock['symbol']}："
        f"收盤 {stock['close']} ({chg_prefix}{chg}%)｜評分 {stock['strategy_score']}分（{stock['stance']}）"
        f"｜20日支撐 {stock['support_20d']} / 壓力 {stock['resistance_20d']}！"
        f"免費查台美股與60日均線圖 👉 {SITE_DOMAIN}/?symbol={stock['symbol']}"
    )
    share_uri = f"https://line.me/R/msg/text/?{quote(share_msg)}"

    return {
        "type": "flex",
        "altText": f"TWStockPro {stock['symbol']} 收盤 {stock['close']} ({chg_prefix}{chg}%)",
        "contents": {
            "type": "bubble",
            "header": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#0F172A",
                "contents": [
                    {"type": "text", "text": "TWStockPro 股票智能診斷", "color": "#38BDF8", "size": "xs", "weight": "bold"},
                    {"type": "text", "text": f"{stock['symbol']}  {stock['close']} {stock['currency']}", "color": "#FFFFFF", "size": "xl", "weight": "bold", "margin": "sm"},
                    {"type": "text", "text": f"日漲跌 {chg_prefix}{chg}%｜交易日 {stock['trade_date']}", "color": chg_color, "size": "sm", "weight": "bold", "margin": "xs"},
                ],
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {"type": "text", "text": f"策略評分：{stock['strategy_score']} 分（{stock['stance']}）", "weight": "bold", "color": badge_color, "size": "md"},
                    {"type": "separator", "margin": "sm"},
                    {"type": "text", "text": f"均線 MA5/20/60：{stock['ma5']} / {stock['ma20']} / {stock['ma60']}", "size": "sm", "color": "#334155", "wrap": True},
                    {"type": "text", "text": f"RSI(14)：{stock['rsi14']}｜區間風報比：{stock.get('rr_ratio', '-')}", "size": "sm", "color": "#334155"},
                    {"type": "text", "text": f"20日支撐 / 壓力：{stock['support_20d']} / {stock['resistance_20d']}", "size": "sm", "color": "#334155"},
                    {"type": "text", "text": f"⚠️ {alerts_text}", "size": "xs", "color": "#B45309", "wrap": True, "margin": "sm"},
                    {"type": "text", "text": f"💡 傳送「加自選 {stock['symbol']}」可加入雲端自選股", "size": "xxs", "color": "#64748B", "margin": "sm"},
                    {"type": "text", "text": "※ 僅供技術研究參考，非投資建議。", "size": "xxs", "color": "#94A3B8"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#0284C7",
                        "action": {
                            "type": "uri",
                            "label": "🌐 看 60 日均線與 4 大策略",
                            "uri": f"{SITE_DOMAIN}/?symbol={stock['symbol']}",
                        },
                    },
                    {
                        "type": "button",
                        "style": "secondary",
                        "action": {
                            "type": "uri",
                            "label": "📤 分享這份診斷給股友",
                            "uri": share_uri,
                        },
                    },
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


@app.post("/line/webhook")
async def line_webhook(request: Request, x_line_signature: str | None = Header(default=None)):
    body = await request.body()
    if LINE_CHANNEL_SECRET and not _verify_line_signature(body, x_line_signature):
        raise HTTPException(status_code=400, detail="Invalid LINE signature")

    payload = json.loads(body.decode("utf-8"))
    for event in payload.get("events", []):
        if event.get("type") != "message":
            continue
        msg = event.get("message", {})
        if msg.get("type") != "text":
            continue

        reply_token = event.get("replyToken")
        user_id = event.get("source", {}).get("userId", "anonymous")
        user_text = (msg.get("text") or "").strip()

        # 1. 說明 / 指令選單
        if user_text.lower() in {"help", "說明", "教學", "選單", "指令"}:
            _reply_line_messages(reply_token, [{
                "type": "text",
                "text": (
                    "📈 TWStockPro 股票智能指令大全：\n\n"
                    "1️⃣ 查個股（中英文皆可）：\n"
                    "   輸入「台積電」、「2330」、「00878」、「輝達」、「NVDA」、「大盤」\n"
                    "2️⃣ 熱門股多空排行：\n"
                    "   輸入「熱門」或「排行」\n"
                    "3️⃣ 個人雲端自選股體檢：\n"
                    "   輸入「加自選 2330」、「刪自選 2330」、「自選」\n"
                    "4️⃣ 近30天跨平台社群輿情：\n"
                    "   輸入「輿情 AI」或「輿情 輝達」\n\n"
                    f"🌐 獨立完整網站：{SITE_DOMAIN}"
                ),
            }])
            continue

        # 2. 熱門多空紅綠燈排行
        if user_text in {"熱門", "排行", "排行榜", "熱門股"}:
            hot = _get_hot_stocks()
            lines = ["🔥 【台美股熱門即時多空紅綠燈排行】\n"]
            for i, h in enumerate(hot, start=1):
                lamp = "🟢" if h["strategy_score"] >= 68 else ("🔴" if h["strategy_score"] <= 38 else "🟡")
                sign = "+" if h["daily_change_pct"] >= 0 else ""
                lines.append(f"{i}. {lamp} {h['label']}({h['symbol']}) {h['close']} ({sign}{h['daily_change_pct']}%)｜{h['strategy_score']}分")
            lines.append(f"\n💡 直接輸入任一代碼看詳細診斷\n🌐 完整網站：{SITE_DOMAIN}")
            _reply_line_messages(reply_token, [{"type": "text", "text": "\n".join(lines)}])
            continue

        # 3. 雲端自選股：加自選 / 刪自選 / 自選一鍵體檢
        if user_text.startswith("加自選"):
            target = user_text[3:].strip()
            if not target:
                _reply_line_messages(reply_token, [{"type": "text", "text": "請輸入代碼或中文名稱，例如：加自選 2330 或 加自選 台積電"}])
                continue
            norm = normalize_symbol(target)
            wl = ontology_engine.add_watchlist(user_id, norm)
            _reply_line_messages(reply_token, [{"type": "text", "text": f"⭐ 已將 {norm} 加入您的雲端自選股！\n目前自選清單：{', '.join(wl)}\n\n隨時輸入「自選」即可一鍵全盤體檢！"}])
            continue

        if user_text.startswith("刪自選"):
            target = user_text[3:].strip()
            norm = normalize_symbol(target)
            wl = ontology_engine.remove_watchlist(user_id, norm)
            _reply_line_messages(reply_token, [{"type": "text", "text": f"🗑️ 已移除 {norm}。\n目前自選清單：{', '.join(wl) if wl else '（目前為空）'}"}])
            continue

        if user_text in {"自選", "自選股", "我的自選", "體檢"}:
            wl = ontology_engine.get_watchlist(user_id)
            if not wl:
                _reply_line_messages(reply_token, [{"type": "text", "text": "您還沒有設定自選股喔！\n傳送「加自選 2330」或「加自選 NVDA」即可建立專屬自選股清單。"}])
                continue
            lines = ["⭐ 【您的雲端自選股一鍵體檢】\n"]
            for sym in wl[:8]:
                st, _ = _get_stock_cached(sym)
                if "error" in st:
                    lines.append(f"• {sym}：暫無資料")
                    continue
                lamp = "🟢" if st["strategy_score"] >= 68 else ("🔴" if st["strategy_score"] <= 38 else "🟡")
                sign = "+" if st["daily_change_pct"] >= 0 else ""
                lines.append(f"{lamp} {st['symbol']}：{st['close']} ({sign}{st['daily_change_pct']}%)｜{st['strategy_score']}分（{st['stance']}）")
            lines.append(f"\n🌐 網站多維追蹤表：{SITE_DOMAIN}")
            _reply_line_messages(reply_token, [{"type": "text", "text": "\n".join(lines)}])
            continue

        # 4. 近 30 天跨平台社群輿情（last30days）
        if user_text.startswith(("輿情", "情報")):
            topic = user_text[2:].strip() or "AI Agent"
            intel = gather_last30days_intel(topic, days=30)
            top3 = intel.get("items", [])[:3]
            if not top3:
                reply_txt = f"近 30 天暫無「{topic}」的高熱度社群情報。"
            else:
                lines = [f"🔥 近 30 天「{topic}」跨平台真實社群熱議 TOP 3："]
                for i, it in enumerate(top3, start=1):
                    lines.append(f"{i}. [{it['source']}] {it['title'][:50]}\n   {it['summary']}\n   {it['url']}")
                reply_txt = "\n\n".join(lines)
            _reply_line_messages(reply_token, [{"type": "text", "text": reply_txt}])
            continue

        # 5. 個股查詢（支援中文名與代碼）
        sym = _extract_symbol_from_text(user_text)
        if sym:
            stock, verify = _get_stock_cached(sym)
            if "error" in stock or not verify:
                _reply_line_messages(reply_token, [{"type": "text", "text": f"查無「{sym}」，請輸入正確台股代碼／名稱（如 2330、台積電、00878）或美股代碼（如 NVDA、輝達）。"}])
            else:
                _reply_line_messages(reply_token, [_build_stock_flex(stock, verify)])
        else:
            _reply_line_messages(reply_token, [{
                "type": "text",
                "text": f"直接輸入股名或代碼（如「台積電」、「00878」、「NVDA」）、或輸入「熱門」、「自選」、「說明」即可體驗！\n🌐 {SITE_DOMAIN}",
            }])

    return {"status": "ok"}


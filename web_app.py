# -*- coding: utf-8 -*-
"""
TWStockPro 獨立股票查詢系統 + LINE 官方帳號雙向 Webhook 整合伺服器
- 獨立網頁：https://twstockpro.com (本機預覽 http://127.0.0.1:8000)
- LINE Webhook：https://twstockpro.com/line/webhook
- 隱私權與條款：https://twstockpro.com/privacy 、 https://twstockpro.com/terms
"""

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import requests

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

from stock_analyzer import analyze_stock, normalize_symbol, push_webhook_notification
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
LINE_CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET", "")
LINE_CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")

app = FastAPI(title="TWStockPro 股票智能查詢系統", version="1.0.0")
ontology_engine = AutoOntologyEngine(BASE_DIR / "data/omni_hub.db", BASE_DIR / "data/ontology.json")


class PushLinePayload(BaseModel):
    symbol: str


# ========================
# 1. 獨立網頁與合規靜態頁面
# ========================
@app.get("/", response_class=HTMLResponse)
def serve_home():
    return FileResponse(BASE_DIR / "index.html")


@app.get("/health")
def health_check():
    return {"status": "ok", "site": SITE_DOMAIN, "line_configured": bool(LINE_CHANNEL_ACCESS_TOKEN)}


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page():
    return """<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="UTF-8"><title>隱私權政策｜TWStockPro 股票智能</title>
    <style>body{font-family:"Microsoft JhengHei",sans-serif;max-width:780px;margin:40px auto;padding:0 20px;line-height:1.8;background:#0b1120;color:#e2e8f0;}a{color:#38bdf8;}</style></head>
    <body><h1>隱私權政策（Privacy Policy）</h1>
    <p>TWStockPro 股票智能（以下稱本服務，網址 https://twstockpro.com 及對應 LINE 官方帳號「股票智能」）重視您的個人資料保護。</p>
    <ul><li>本服務僅於您主動查詢股票代碼或訂閱訊息時，處理必要之查詢指令與 LINE 訊息回覆，不會收集或販售您的敏感財務個資。</li>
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
# 2. 股票查詢 / 社群情報 / 本體 SQL / LINE 推播 API
# ========================
@app.get("/api/stock")
def api_stock(symbol: str = Query("2330.TW", description="台股或美股代碼，例如 2330、0050、NVDA")):
    norm = normalize_symbol(symbol)
    stock = analyze_stock(norm)
    if "error" in stock:
        return JSONResponse(status_code=400, content=stock)

    verify = verify_stock_and_intel(
        [stock],
        {"items": []},
        lean_output_path=BASE_DIR / "output/VerifiedBounds.lean",
    )
    ontology_engine.ingest_run([stock], {"query": norm, "items": []}, verify)
    return {"stock": stock, "verification": verify}


@app.get("/api/intel")
def api_intel(topic: str = Query("AI Agent"), days: int = Query(30, ge=1, le=90)):
    return gather_last30days_intel(topic, days=days)


@app.get("/api/ontology")
def api_ontology(metric: str = Query("latest_stock_scores")):
    return ontology_engine.query_metric(metric)


@app.post("/api/push-line")
def api_push_line(payload: PushLinePayload):
    norm = normalize_symbol(payload.symbol)
    stock = analyze_stock(norm)
    if "error" in stock:
        raise HTTPException(status_code=400, detail=stock["error"])

    arrow = "🔺" if stock["daily_change_pct"] >= 0 else "🔻"
    body = (
        f"🔹 {stock['symbol']}（{stock['trade_date']}）\n"
        f"收盤：{stock['close']} {stock['currency']} {arrow}{stock['daily_change_pct']:+.2f}%\n"
        f"綜合評分：{stock['strategy_score']} 分｜{stock['stance']}\n"
        f"MA5 / MA20 / MA60：{stock['ma5']} / {stock['ma20']} / {stock['ma60']}\n"
        f"RSI(14)：{stock['rsi14']}｜年化波動：{stock['vol_annual_pct']}%\n"
        f"20日支撐 / 壓力：{stock['support_20d']} / {stock['resistance_20d']}\n"
        + (f"⚠️ 警報：{'；'.join(stock['alerts'])}\n" if stock.get("alerts") else "")
        + f"\n🌐 完整互動圖表：{SITE_DOMAIN}/?symbol={stock['symbol']}\n"
        "※ 僅供技術研究參考，非投資建議。"
    )
    res = push_webhook_notification(f"📈 TWStockPro 個股快訊：{stock['symbol']}", body)
    return {"symbol": stock["symbol"], "push_result": res}


# ========================
# 3. LINE 官方帳號雙向 Webhook（Flex Message 卡片自動回覆）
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
                    {"type": "text", "text": "TWStockPro 股票智能分析", "color": "#38BDF8", "size": "xs", "weight": "bold"},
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
                    {"type": "text", "text": f"RSI(14)：{stock['rsi14']}｜年化波動：{stock['vol_annual_pct']}%", "size": "sm", "color": "#334155"},
                    {"type": "text", "text": f"20日支撐 / 壓力：{stock['support_20d']} / {stock['resistance_20d']}", "size": "sm", "color": "#334155"},
                    {"type": "text", "text": f"形式化驗真：{verify['passed_checks']}/{verify['total_checks']} 通過", "size": "xs", "color": "#16A34A", "weight": "bold"},
                    {"type": "text", "text": f"⚠️ {alerts_text}", "size": "xs", "color": "#B45309", "wrap": True, "margin": "sm"},
                    {"type": "text", "text": "※ 僅供技術研究參考，非投資建議。", "size": "xxs", "color": "#94A3B8", "margin": "md"},
                ],
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "contents": [
                    {
                        "type": "button",
                        "style": "primary",
                        "color": "#0284C7",
                        "action": {
                            "type": "uri",
                            "label": "🌐 在 twstockpro.com 看互動圖表",
                            "uri": f"{SITE_DOMAIN}/?symbol={stock['symbol']}",
                        },
                    }
                ],
            },
        },
    }


def _extract_symbol_from_text(text: str) -> str | None:
    cleaned = text.strip().upper().replace("查", "").replace("股價", "").strip()
    m = re.match(r"^([A-Z0-9]{1,6}(?:\.[A-Z]{1,3})?)$", cleaned)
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
        user_text = (msg.get("text") or "").strip()

        if user_text.lower() in {"help", "說明", "教學", "選單"}:
            _reply_line_messages(reply_token, [{
                "type": "text",
                "text": (
                    "📈 歡迎使用 TWStockPro 股票智能查詢！\n\n"
                    "直接輸入以下指令即可即時查詢：\n"
                    "• 台股代碼：2330、0050、2317\n"
                    "• 美股代碼：NVDA、AAPL、TSLA\n"
                    "• 社群輿情：輿情 AI Agent\n\n"
                    f"🌐 獨立網站：{SITE_DOMAIN}"
                ),
            }])
            continue

        if user_text.startswith(("輿情", "情報")):
            topic = user_text[2:].strip() or "AI Agent"
            intel = gather_last30days_intel(topic, days=30)
            top3 = intel.get("items", [])[:3]
            if not top3:
                reply_txt = f"近 30 天暫無「{topic}」的高熱度社群情報。"
            else:
                lines = [f"🔥 近 30 天「{topic}」社群熱議 TOP 3："]
                for i, it in enumerate(top3, start=1):
                    lines.append(f"{i}. [{it['source']}] {it['title'][:50]}\n   {it['summary']}\n   {it['url']}")
                reply_txt = "\n\n".join(lines)
            _reply_line_messages(reply_token, [{"type": "text", "text": reply_txt}])
            continue

        sym = _extract_symbol_from_text(user_text)
        if sym:
            stock = analyze_stock(sym)
            if "error" in stock:
                _reply_line_messages(reply_token, [{"type": "text", "text": f"查無代碼「{sym}」或暫無行情資料，請輸入正確台股（如 2330）或美股代碼（如 NVDA）。"}])
            else:
                verify = verify_stock_and_intel([stock], {"items": []}, BASE_DIR / "output/VerifiedBounds.lean")
                ontology_engine.ingest_run([stock], {"query": stock["symbol"], "items": []}, verify)
                _reply_line_messages(reply_token, [_build_stock_flex(stock, verify)])
        else:
            _reply_line_messages(reply_token, [{
                "type": "text",
                "text": f"請直接輸入台股代碼（如 2330、0050）或美股代碼（如 NVDA），或前往 {SITE_DOMAIN} 查看完整看板！",
            }])

    return {"status": "ok"}


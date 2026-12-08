# -*- coding: utf-8 -*-
"""
模組 2：AI 多策略股票自動分析與推播引擎（整合 Daily Stock Analysis 核心理念）
- 支援台股（如 2330.TW）、美股（如 NVDA）、港股（如 0700.HK）即時行情與歷史 K 線
- 自動計算 MA5/MA20/MA60、RSI(14)、MACD、布林通道、近 20 日支撐／壓力點位與風險警報
- 支援推送至 Telegram / Discord / Slack / 企業微信 / 飛書 Webhook
- 免責聲明：本模組僅作技術學習與資料研究，非投資建議
"""

from datetime import datetime, timezone
import math
import os
import requests


HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def _sma(values: list[float], window: int) -> float | None:
    if len(values) < window:
        return None
    return sum(values[-window:]) / window


def _ema_series(values: list[float], span: int) -> list[float]:
    if not values:
        return []
    alpha = 2 / (span + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(alpha * v + (1 - alpha) * out[-1])
    return out


def _rsi(values: list[float], period: int = 14) -> float | None:
    if len(values) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(values)):
        diff = values[i] - values[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def normalize_symbol(raw: str) -> str:
    """智慧辨識台股／美股代碼：純數字 4-6 碼（含 ETF 如 0050、00878）自動補上 .TW。"""
    s = (raw or "").strip().upper()
    if not s:
        return "2330.TW"
    if "." in s:
        return s
    if s.isdigit() and 4 <= len(s) <= 6:
        return f"{s}.TW"
    return s


def analyze_stock(symbol: str, range_period: str = "6mo") -> dict:
    """抓取指定標的之日線資料並產出多策略決策看板與風險警報。"""
    symbol = normalize_symbol(symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {"interval": "1d", "range": range_period}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        payload = resp.json()
        result = payload["chart"]["result"][0]
        meta = result.get("meta", {})
        quote = result["indicators"]["quote"][0]
        timestamps = result.get("timestamp", [])

        closes, highs, lows, volumes, dates = [], [], [], [], []
        for ts, c, h, l, v in zip(
            timestamps,
            quote.get("close", []),
            quote.get("high", []),
            quote.get("low", []),
            quote.get("volume", []),
        ):
            if c is not None and h is not None and l is not None:
                dates.append(datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%m/%d"))
                closes.append(float(c))
                highs.append(float(h))
                lows.append(float(l))
                volumes.append(int(v or 0))

        if len(closes) < 20:
            return {"symbol": symbol, "error": "有效歷史交易日資料不足 20 日"}

        last_close = closes[-1]
        prev_close = closes[-2]
        daily_change_pct = ((last_close - prev_close) / prev_close) * 100.0

        ma5 = _sma(closes, 5)
        ma20 = _sma(closes, 20)
        ma60 = _sma(closes, 60)
        rsi14 = _rsi(closes, 14)

        ema12 = _ema_series(closes, 12)
        ema26 = _ema_series(closes, 26)
        dif_series = [a - b for a, b in zip(ema12, ema26)]
        dea_series = _ema_series(dif_series, 9)
        macd_dif = dif_series[-1]
        macd_dea = dea_series[-1]
        macd_hist = (macd_dif - macd_dea) * 2

        # 布林通道 (20日, 2倍標準差)
        recent20 = closes[-20:]
        std20 = math.sqrt(sum((x - ma20) ** 2 for x in recent20) / 20)
        boll_upper = ma20 + 2 * std20
        boll_lower = ma20 - 2 * std20

        # 近 20 日支撐與壓力點位
        support_20d = min(lows[-20:])
        resistance_20d = max(highs[-20:])

        # 年化波動率估算 (近 20 日)
        rets = [(closes[i] - closes[i - 1]) / closes[i - 1] for i in range(len(closes) - 20, len(closes))]
        mean_ret = sum(rets) / len(rets)
        vol_daily = math.sqrt(sum((r - mean_ret) ** 2 for r in rets) / len(rets))
        vol_annual_pct = vol_daily * math.sqrt(252) * 100.0

        # 多策略訊號與風險警報評分 (0-100)
        score = 50
        signals = []
        alerts = []

        if ma5 and ma20 and ma5 > ma20:
            score += 12
            signals.append("短中期均線多頭排列（MA5 > MA20）")
        elif ma5 and ma20:
            score -= 12
            signals.append("短中期均線偏空（MA5 < MA20）")

        if ma60 and last_close > ma60:
            score += 10
            signals.append("股價站穩季線之上（Close > MA60）")
        elif ma60:
            score -= 10
            alerts.append("股價跌破季線支撐（Close < MA60）")

        if macd_hist > 0:
            score += 8
            signals.append("MACD 柱狀體為正，多方動能佔優")
        else:
            score -= 8
            signals.append("MACD 柱狀體偏弱，動能收斂")

        if rsi14 is not None:
            if rsi14 >= 70:
                score -= 6
                alerts.append(f"RSI(14) 達 {rsi14:.1f}，進入超買警戒區，留意短線回檔")
            elif rsi14 <= 30:
                score += 6
                alerts.append(f"RSI(14) 僅 {rsi14:.1f}，進入超賣區，留意反彈契機")
            else:
                signals.append(f"RSI(14) 為 {rsi14:.1f}，處於中性健康區間")

        if last_close >= boll_upper:
            alerts.append("價格觸及或突破布林上軌，追高風險偏高")
        elif last_close <= boll_lower:
            alerts.append("價格觸及布林下軌，短線波動劇烈")

        if vol_annual_pct >= 45:
            alerts.append(f"近 20 日年化波動率達 {vol_annual_pct:.1f}%，屬高波動標的")

        score = max(0, min(100, score))
        if score >= 68:
            stance = "偏多觀察（強勢結構）"
        elif score <= 38:
            stance = "保守防禦（偏空結構）"
        else:
            stance = "中性震盪（區間觀察）"

        last_trade_date = (
            datetime.fromtimestamp(timestamps[-1], tz=timezone.utc).strftime("%Y-%m-%d")
            if timestamps else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        )

        # 建立近 60 日走勢與 MA5/MA20 序列供前端繪圖
        chart_len = min(60, len(closes))
        start_idx = len(closes) - chart_len
        history = []
        for idx in range(start_idx, len(closes)):
            sub = closes[: idx + 1]
            history.append({
                "date": dates[idx],
                "close": round(closes[idx], 2),
                "ma5": round(sum(sub[-5:]) / 5, 2) if len(sub) >= 5 else None,
                "ma20": round(sum(sub[-20:]) / 20, 2) if len(sub) >= 20 else None,
            })

        return {
            "symbol": symbol.upper(),
            "short_name": meta.get("shortName") or meta.get("longName") or symbol.upper(),
            "currency": meta.get("currency", "USD"),
            "exchange": meta.get("exchangeName", "N/A"),
            "trade_date": last_trade_date,
            "close": round(last_close, 2),
            "prev_close": round(prev_close, 2),
            "daily_change_pct": round(daily_change_pct, 2),
            "volume": volumes[-1],
            "ma5": round(ma5, 2) if ma5 else None,
            "ma20": round(ma20, 2) if ma20 else None,
            "ma60": round(ma60, 2) if ma60 else None,
            "rsi14": round(rsi14, 2) if rsi14 else None,
            "macd_dif": round(macd_dif, 3),
            "macd_dea": round(macd_dea, 3),
            "macd_hist": round(macd_hist, 3),
            "boll_upper": round(boll_upper, 2),
            "boll_lower": round(boll_lower, 2),
            "support_20d": round(support_20d, 2),
            "resistance_20d": round(resistance_20d, 2),
            "vol_annual_pct": round(vol_annual_pct, 2),
            "strategy_score": score,
            "stance": stance,
            "signals": signals,
            "alerts": alerts,
            "history": history,
            "disclaimer": "僅作學習與技術研究，不構成任何投資建議。",
        }
    except Exception as exc:
        return {"symbol": symbol.upper(), "error": str(exc)}


def push_webhook_notification(title: str, markdown_body: str) -> dict:
    """
    若環境變數設定了 Webhook，則自動推送復盤報告：
    - OMNI_DISCORD_WEBHOOK
    - OMNI_SLACK_WEBHOOK
    - OMNI_WECOM_WEBHOOK（企業微信）
    - OMNI_FEISHU_WEBHOOK（飛書）
    - OMNI_TELEGRAM_BOT_TOKEN + OMNI_TELEGRAM_CHAT_ID
    """
    sent = []
    webhooks = [
        ("Discord", os.getenv("OMNI_DISCORD_WEBHOOK"), lambda t, b: {"content": f"**{t}**\n{b[:1850]}"}),
        ("Slack", os.getenv("OMNI_SLACK_WEBHOOK"), lambda t, b: {"text": f"*{t}*\n{b[:2800]}"}),
        ("WeCom", os.getenv("OMNI_WECOM_WEBHOOK"), lambda t, b: {"msgtype": "markdown", "markdown": {"content": f"### {t}\n{b[:3500]}"}}),
        ("Feishu", os.getenv("OMNI_FEISHU_WEBHOOK"), lambda t, b: {"msg_type": "text", "content": {"text": f"{t}\n{b[:3500]}"}}),
    ]
    for name, url, payload_fn in webhooks:
        if not url:
            continue
        try:
            r = requests.post(url, json=payload_fn(title, markdown_body), timeout=10)
            sent.append({"channel": name, "status": r.status_code})
        except Exception as exc:
            sent.append({"channel": name, "error": str(exc)})

    tg_token = os.getenv("OMNI_TELEGRAM_BOT_TOKEN")
    tg_chat = os.getenv("OMNI_TELEGRAM_CHAT_ID")
    if tg_token and tg_chat:
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                json={"chat_id": tg_chat, "text": f"{title}\n\n{markdown_body[:3800]}"},
                timeout=10,
            )
            sent.append({"channel": "Telegram", "status": r.status_code})
        except Exception as exc:
            sent.append({"channel": "Telegram", "error": str(exc)})

    line_token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    line_user_id = os.getenv("LINE_TARGET_USER_ID")
    if line_token:
        line_headers = {
            "Authorization": f"Bearer {line_token}",
            "Content-Type": "application/json",
        }
        line_text = f"{title}\n\n{markdown_body}"[:4900]
        try:
            if line_user_id:
                r = requests.post(
                    "https://api.line.me/v2/bot/message/push",
                    headers=line_headers,
                    json={"to": line_user_id, "messages": [{"type": "text", "text": line_text}]},
                    timeout=10,
                )
                sent.append({"channel": "LINE Push", "status": r.status_code, "resp": r.text[:200]})
            else:
                r = requests.post(
                    "https://api.line.me/v2/bot/message/broadcast",
                    headers=line_headers,
                    json={"messages": [{"type": "text", "text": line_text}]},
                    timeout=10,
                )
                sent.append({"channel": "LINE Broadcast", "status": r.status_code, "resp": r.text[:200]})
        except Exception as exc:
            sent.append({"channel": "LINE", "error": str(exc)})

    return {"pushed_channels": sent, "configured": len(sent) > 0}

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
import re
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


POPULAR_ALIASES = {
    "大盤": "^TWII", "加權": "^TWII", "加權指數": "^TWII", "台股": "^TWII",
    "台積電": "2330.TW", "護國神山": "2330.TW", "鴻海": "2317.TW", "聯發科": "2454.TW",
    "廣達": "2382.TW", "緯創": "3231.TW", "技嘉": "2376.TW", "華碩": "2357.TW",
    "微星": "2377.TW", "奇鋐": "3017.TW", "世芯": "3661.TW", "創意": "3443.TW",
    "台達電": "2308.TW", "聯電": "2303.TW", "日月光": "3711.TW", "大立光": "3008.TW",
    "欣興": "3037.TW", "長榮": "2603.TW", "陽明": "2609.TW", "萬海": "2615.TW",
    "長榮航": "2618.TW", "華航": "2610.TW", "中鋼": "2002.TW", "台塑": "1301.TW",
    "中華電": "2412.TW", "富邦金": "2881.TW", "國泰金": "2882.TW", "中信金": "2891.TW",
    "玉山金": "2884.TW", "兆豐金": "2886.TW", "第一金": "2892.TW", "元大金": "2885.TW",
    "開發金": "2883.TW", "凱基金": "2883.TW", "統一": "1216.TW", "台灣50": "0050.TW",
    "元大台灣50": "0050.TW", "高股息": "0056.TW", "元大高股息": "0056.TW",
    "國泰永續高股息": "00878.TW", "群益高息": "00919.TW", "復華科技優息": "00929.TW",
    "美債": "00679B.TWO", "輝達": "NVDA", "英偉達": "NVDA", "蘋果": "AAPL",
    "特斯拉": "TSLA", "微軟": "MSFT", "谷歌": "GOOGL", "亞馬遜": "AMZN",
    "臉書": "META", "超微": "AMD", "英特爾": "INTC", "台積電ADR": "TSM",
    "博通": "AVGO", "美超微": "SMCI", "比特幣": "BTC-USD", "以太幣": "ETH-USD",
}


CHINESE_NAME_MAP = {
    "^TWII": "台灣加權大盤", "2330.TW": "台積電", "2317.TW": "鴻海", "2454.TW": "聯發科",
    "2382.TW": "廣達", "3231.TW": "緯創", "2376.TW": "技嘉", "2357.TW": "華碩",
    "2377.TW": "微星", "3017.TW": "奇鋐", "3661.TW": "世芯-KY", "3443.TW": "創意",
    "2308.TW": "台達電", "2303.TW": "聯電", "3711.TW": "日月光投控", "3008.TW": "大立光",
    "3037.TW": "欣興", "2603.TW": "長榮", "2609.TW": "陽明", "2615.TW": "萬海",
    "2618.TW": "長榮航", "2610.TW": "華航", "2002.TW": "中鋼", "1301.TW": "台塑",
    "2412.TW": "中華電", "2881.TW": "富邦金", "2882.TW": "國泰金", "2891.TW": "中信金",
    "2884.TW": "玉山金", "2886.TW": "兆豐金", "2892.TW": "第一金", "2885.TW": "元大金",
    "2883.TW": "凱基金", "1216.TW": "統一", "2353.TW": "宏碁", "2301.TW": "光寶科",
    "2327.TW": "國巨", "2379.TW": "瑞昱", "3034.TW": "聯詠", "2345.TW": "智邦",
    "6669.TW": "緯穎", "2356.TW": "英業達", "2324.TW": "仁寶", "4938.TW": "和碩",
    "0050.TW": "元大台灣50", "0056.TW": "元大高股息", "00878.TW": "國泰永續高股息",
    "00919.TW": "群益台灣精選高息", "00929.TW": "復華台灣科技優息", "00940.TW": "元大台灣價值高息",
    "006208.TW": "富邦台50", "00713.TW": "元大台灣高息低波", "00679B.TWO": "元大美債20年",
    "NVDA": "輝達", "AAPL": "蘋果", "TSLA": "特斯拉", "MSFT": "微軟",
    "GOOGL": "谷歌", "GOOG": "谷歌", "AMZN": "亞馬遜", "META": "Meta 臉書",
    "AMD": "超微", "INTC": "英特爾", "TSM": "台積電 ADR", "AVGO": "博通",
    "SMCI": "美超微", "NFLX": "網飛", "QCOM": "高通", "ASML": "艾司摩爾",
    "ARM": "安謀", "MU": "美光", "ORCL": "甲骨文", "PLTR": "帕蘭泰爾",
    "SPY": "標普500 ETF", "QQQ": "那斯達克100 ETF", "VOO": "先鋒標普500",
    "BTC-USD": "比特幣", "ETH-USD": "以太幣",
}
_ZH_NAME_CACHE: dict[str, str] = {}


def get_chinese_name(symbol: str, fallback: str = "") -> str:
    """取得股票繁體中文名稱：先查內建對照表，未收錄者自動查詢 Yahoo 台灣繁中名稱並快取。"""
    sym = symbol.upper()
    if sym in CHINESE_NAME_MAP:
        return CHINESE_NAME_MAP[sym]
    if sym in _ZH_NAME_CACHE:
        return _ZH_NAME_CACHE[sym]
    try:
        r = requests.get(
            "https://query1.finance.yahoo.com/v1/finance/search",
            params={"q": sym, "lang": "zh-Hant-TW", "region": "TW", "quotesCount": 3},
            headers=HEADERS,
            timeout=5,
        )
        if r.status_code == 200:
            for q in r.json().get("quotes", []):
                if (q.get("symbol") or "").upper() == sym:
                    zh = q.get("shortname") or q.get("longname")
                    if zh:
                        _ZH_NAME_CACHE[sym] = zh
                        return zh
    except Exception:
        pass
    return fallback or sym


def normalize_symbol(raw: str) -> str:
    """智慧辨識台股中文名稱與代碼：支援中文別名與純數字自動補 .TW。"""
    s = (raw or "").strip()
    if not s:
        return "2330.TW"
    if s in POPULAR_ALIASES:
        return POPULAR_ALIASES[s]
    su = s.upper()
    if su in POPULAR_ALIASES:
        return POPULAR_ALIASES[su]
    if "." in su or su.startswith("^") or "-" in su:
        return su
    if su.isdigit() and 4 <= len(su) <= 6:
        return f"{su}.TW"
    if re.match(r"^\d{4,5}[A-Z]$", su):
        return f"{su}.TWO"
    return su


def _kd_series(highs: list[float], lows: list[float], closes: list[float], period: int = 9) -> tuple[float | None, float | None, str]:
    if len(closes) < period:
        return None, None, "資料不足"
    k, d = 50.0, 50.0
    prev_k, prev_d = 50.0, 50.0
    for i in range(period - 1, len(closes)):
        hh = max(highs[i - period + 1 : i + 1])
        ll = min(lows[i - period + 1 : i + 1])
        rsv = 50.0 if hh == ll else ((closes[i] - ll) / (hh - ll)) * 100.0
        prev_k, prev_d = k, d
        k = (2.0 / 3.0) * k + (1.0 / 3.0) * rsv
        d = (2.0 / 3.0) * d + (1.0 / 3.0) * k
    if prev_k <= prev_d and k > d:
        status = "黃金交叉"
    elif prev_k >= prev_d and k < d:
        status = "死亡交叉"
    elif k >= 80:
        status = "高檔鈍化"
    elif k <= 20:
        status = "低檔超賣"
    elif k > d:
        status = "多方排列"
    else:
        status = "空方排列"
    return round(k, 1), round(d, 1), status


def analyze_stock(symbol: str, range_period: str = "1y") -> dict:
    """抓取指定標的之日線資料並產出多策略決策看板、KD、股息殖利率與風險警報。"""
    symbol = normalize_symbol(symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {"interval": "1d", "range": range_period, "events": "div"}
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
        k9, d9, kd_status = _kd_series(highs, lows, closes, 9)

        # 解析近一年現金股利與預估殖利率
        divs_map = result.get("events", {}).get("dividends", {}) or {}
        div_list = sorted(divs_map.values(), key=lambda x: x.get("date", 0))
        annual_div = round(sum(float(x.get("amount", 0)) for x in div_list), 2)
        div_yield_pct = round((annual_div / last_close) * 100.0, 2) if (annual_div > 0 and last_close > 0) else 0.0
        last_ex_div = (
            datetime.fromtimestamp(div_list[-1]["date"], tz=timezone.utc).strftime("%Y/%m/%d")
            if div_list else None
        )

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

        # 計算風險報酬比 (Risk / Reward Ratio) 與 4 大策略視角解讀
        upside = max(0.01, resistance_20d - last_close)
        downside = max(0.01, last_close - support_20d)
        rr_ratio = round(upside / downside, 2)

        strategies = {
            "短線動能": (
                f"RSI(14)={round(rsi14,1) if rsi14 else '-'}，MACD柱狀體{'翻正偏多' if macd_hist > 0 else '偏弱整理'}；"
                f"{'短線動能轉強，留意突破壓力位量能。' if (ma5 and ma20 and ma5 > ma20 and macd_hist > 0) else '短線尚未明確轉強，宜等待均線翻揚。'}"
            ),
            "波段趨勢": (
                f"股價{'站穩' if (ma60 and last_close > ma60) else '低於'}季線({round(ma60,2) if ma60 else '-'})，"
                f"20日區間 {round(support_20d,2)} ~ {round(resistance_20d,2)}；"
                f"{'中線結構偏多，可沿月線觀察。' if (ma60 and last_close > ma60) else '中線仍在修正結構，切勿盲目接刀。'}"
            ),
            "存股穩健": (
                f"年化波動率 {round(vol_annual_pct,1)}%，"
                f"{'波動偏高，適合分批小額佈局控制風險。' if vol_annual_pct >= 35 else '波動相對溫和，適合搭配基本面定期分批觀察。'}"
            ),
            "風控防禦": (
                f"20日強支撐參考 {round(support_20d,2)}，上檔壓力 {round(resistance_20d,2)}，區間風報比約 {rr_ratio}；"
                f"{'上檔空間相對下檔較具優勢，但仍須嚴守支撐防守線。' if rr_ratio >= 1.5 else '目前貼近壓力或風報比偏低，追高風險較高。'}"
            ),
        }

        raw_name = meta.get("shortName") or meta.get("longName") or symbol.upper()
        zh_name = get_chinese_name(symbol.upper(), fallback=raw_name)

        return {
            "symbol": symbol.upper(),
            "short_name": zh_name,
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
            "k9": k9,
            "d9": d9,
            "kd_status": kd_status,
            "annual_dividend": annual_div,
            "dividend_yield_pct": div_yield_pct,
            "last_ex_div_date": last_ex_div,
            "macd_dif": round(macd_dif, 3),
            "macd_dea": round(macd_dea, 3),
            "macd_hist": round(macd_hist, 3),
            "boll_upper": round(boll_upper, 2),
            "boll_lower": round(boll_lower, 2),
            "support_20d": round(support_20d, 2),
            "resistance_20d": round(resistance_20d, 2),
            "rr_ratio": rr_ratio,
            "vol_annual_pct": round(vol_annual_pct, 2),
            "strategy_score": score,
            "stance": stance,
            "signals": signals,
            "alerts": alerts,
            "strategies": strategies,
            "history": history,
            "disclaimer": "僅作學習與技術研究，不構成任何投資建議。",
        }
    except Exception as exc:
        return {"symbol": symbol.upper(), "error": str(exc)}


RANGE_CONFIG = {
    "1d": ("1d", "5m"),
    "5d": ("5d", "15m"),
    "1mo": ("1mo", "1d"),
    "6mo": ("6mo", "1d"),
    "ytd": ("ytd", "1d"),
    "1y": ("1y", "1d"),
    "5y": ("5y", "1wk"),
    "max": ("max", "1mo"),
}


def fetch_chart_series(symbol: str, range_key: str = "1d") -> dict:
    """抓取指定時間區間（1d/5d/1mo/6mo/ytd/1y/5y/max）之互動走勢資料與報價摘要。"""
    norm = normalize_symbol(symbol)
    rk = range_key.lower() if range_key else "1d"
    y_range, y_interval = RANGE_CONFIG.get(rk, ("1d", "5m"))

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{norm}"
    params = {"interval": y_interval, "range": y_range}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        result = resp.json()["chart"]["result"][0]
        meta = result.get("meta", {})
        tz_offset = int(meta.get("gmtoffset", 28800))
        quote = result["indicators"]["quote"][0]
        timestamps = result.get("timestamp", [])
        closes_raw = quote.get("close", [])
        opens_raw = quote.get("open", [])
        highs_raw = quote.get("high", [])
        lows_raw = quote.get("low", [])

        points = []
        valid_closes = []
        vols_raw = quote.get("volume", [])
        for idx, ts in enumerate(timestamps):
            c = closes_raw[idx] if idx < len(closes_raw) else None
            if c is None:
                continue
            c_val = round(float(c), 2)
            o_raw = opens_raw[idx] if idx < len(opens_raw) and opens_raw[idx] is not None else c_val
            h_raw = highs_raw[idx] if idx < len(highs_raw) and highs_raw[idx] is not None else max(c_val, float(o_raw))
            l_raw = lows_raw[idx] if idx < len(lows_raw) and lows_raw[idx] is not None else min(c_val, float(o_raw))
            v_raw = int(vols_raw[idx] or 0) if idx < len(vols_raw) else 0
            o_val = round(float(o_raw), 2)
            h_val = round(max(float(h_raw), o_val, c_val), 2)
            l_val = round(min(float(l_raw), o_val, c_val), 2)

            valid_closes.append(c_val)
            local_dt = datetime.fromtimestamp(ts + tz_offset, tz=timezone.utc)
            if rk == "1d":
                ampm = "上午" if local_dt.hour < 12 else "下午"
                h12 = local_dt.hour % 12 or 12
                label = f"{ampm}{h12}:{local_dt.minute:02d}"
                short_x = f"{ampm}{h12}:{local_dt.minute:02d}"
            elif rk == "5d":
                label = f"{local_dt.month}/{local_dt.day} {local_dt.hour:02d}:{local_dt.minute:02d}"
                short_x = f"{local_dt.month}/{local_dt.day}"
            else:
                label = f"{local_dt.year}/{local_dt.month:02d}/{local_dt.day:02d}"
                short_x = f"{local_dt.month}/{local_dt.day}" if rk in ("1mo", "6mo", "ytd", "1y") else f"{local_dt.year}/{local_dt.month:02d}"

            ma5 = round(sum(valid_closes[-5:]) / 5, 2) if len(valid_closes) >= 5 else None
            ma20 = round(sum(valid_closes[-20:]) / 20, 2) if len(valid_closes) >= 20 else None
            points.append({
                "label": label,
                "short_x": short_x,
                "price": c_val,
                "open": o_val,
                "high": h_val,
                "low": l_val,
                "close": c_val,
                "volume": v_raw,
                "ma5": ma5,
                "ma20": ma20,
            })

        if not points:
            return {"symbol": norm, "range": rk, "error": "該時間區間暫無資料"}

        prev_close = float(meta.get("chartPreviousClose") or meta.get("previousClose") or points[0]["price"])
        base_price = prev_close if rk == "1d" else points[0]["price"]
        last_price = points[-1]["price"]
        diff = round(last_price - base_price, 2)
        diff_pct = round((diff / base_price) * 100.0, 2) if base_price else 0.0

        valid_opens = [float(x) for x in opens_raw if x is not None]
        valid_highs = [float(x) for x in highs_raw if x is not None]
        valid_lows = [float(x) for x in lows_raw if x is not None]

        return {
            "symbol": norm,
            "range": rk,
            "currency": meta.get("currency", "USD"),
            "last_price": last_price,
            "prev_close": round(prev_close, 2),
            "base_price": round(base_price, 2),
            "period_diff": diff,
            "period_diff_pct": diff_pct,
            "open": round(valid_opens[0], 2) if valid_opens else None,
            "high": round(max(valid_highs), 2) if valid_highs else None,
            "low": round(min(valid_lows), 2) if valid_lows else None,
            "week52_high": round(float(meta["fiftyTwoWeekHigh"]), 2) if meta.get("fiftyTwoWeekHigh") else None,
            "week52_low": round(float(meta["fiftyTwoWeekLow"]), 2) if meta.get("fiftyTwoWeekLow") else None,
            "volume": meta.get("regularMarketVolume"),
            "points": points,
        }
    except Exception as exc:
        return {"symbol": norm, "range": rk, "error": str(exc)}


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

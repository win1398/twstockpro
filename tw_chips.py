# -*- coding: utf-8 -*-
"""
台灣證交所（TWSE）三大法人每日買賣超籌碼查詢模組
- 免費公開資料源，含記憶體快取（每次查詢極速秒回）
"""

from datetime import datetime, timedelta, timezone
import time
import requests


HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_TWSE_CACHE: tuple[float, str, dict[str, dict]] | None = None


def _to_int(val: str) -> int:
    try:
        return int(str(val).replace(",", "").strip())
    except Exception:
        return 0


def _load_latest_twse_chips() -> tuple[str, dict[str, dict]]:
    """往回尋找最近一個有資料的交易日，抓回全市場三大法人買賣超（單位換算為張）。"""
    global _TWSE_CACHE
    now = time.time()
    if _TWSE_CACHE and (now - _TWSE_CACHE[0]) < 3600:
        return _TWSE_CACHE[1], _TWSE_CACHE[2]

    tw_now = datetime.now(timezone(timedelta(hours=8)))
    for delta in range(0, 8):
        dt = tw_now - timedelta(days=delta)
        if dt.weekday() >= 5:
            continue
        ymd = dt.strftime("%Y%m%d")
        url = f"https://www.twse.com.tw/rwd/zh/fund/T86?response=json&date={ymd}&selectType=ALLBUT0999"
        try:
            r = requests.get(url, headers=HEADERS, timeout=8)
            if r.status_code != 200:
                continue
            j = r.json()
            if j.get("stat") != "OK" or not j.get("data"):
                continue
            mapping: dict[str, dict] = {}
            for row in j["data"]:
                if len(row) < 19:
                    continue
                code = str(row[0]).strip()
                foreign_shares = _to_int(row[4])
                trust_shares = _to_int(row[10])
                dealer_shares = _to_int(row[11])
                total_shares = _to_int(row[18])
                mapping[code] = {
                    "date": dt.strftime("%Y/%m/%d"),
                    "foreign_lots": round(foreign_shares / 1000),
                    "trust_lots": round(trust_shares / 1000),
                    "dealer_lots": round(dealer_shares / 1000),
                    "total_lots": round(total_shares / 1000),
                }
            if mapping:
                date_str = dt.strftime("%Y/%m/%d")
                _TWSE_CACHE = (now, date_str, mapping)
                return date_str, mapping
        except Exception:
            continue
    return "", {}


def get_tw_institutional_chips(symbol: str) -> dict | None:
    """查詢指定台股上市代碼（如 2330.TW）之最新三大法人買賣超張數。"""
    sym = (symbol or "").upper()
    if not sym.endswith(".TW"):
        return None
    code = sym.replace(".TW", "")
    _, mapping = _load_latest_twse_chips()
    return mapping.get(code)

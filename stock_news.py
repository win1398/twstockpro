# -*- coding: utf-8 -*-
"""
個股最新繁體中文財經新聞查詢模組（Google News RSS 台灣版）
- 免費免金鑰，含 10 分鐘記憶體快取
"""

from email.utils import parsedate_to_datetime
import time
from urllib.parse import quote
import xml.etree.ElementTree as ET
import requests


HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_NEWS_CACHE: dict[str, tuple[float, list[dict]]] = {}


def fetch_stock_news(keyword: str, limit: int = 5) -> list[dict]:
    """抓取指定股票名稱或代碼的最新台灣繁體中文財經新聞。"""
    key = (keyword or "").strip()
    if not key:
        return []
    now = time.time()
    cached = _NEWS_CACHE.get(key)
    if cached and (now - cached[0]) < 600:
        return cached[1]

    query = f"{key} 股價 OR 股市"
    url = f"https://news.google.com/rss/search?q={quote(query)}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
    items = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=8)
        resp.raise_for_status()
        root = ET.fromstring(resp.content)
        for item in root.findall(".//item")[:limit]:
            raw_title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            source = (item.findtext("source") or "").strip()
            if " - " in raw_title and source and raw_title.endswith(source):
                title = raw_title[: -(len(source) + 3)].strip()
            else:
                title = raw_title
            pub_fmt = pub_raw[:16]
            try:
                dt = parsedate_to_datetime(pub_raw)
                pub_fmt = dt.strftime("%m/%d %H:%M")
            except Exception:
                pass
            if title and link:
                items.append({
                    "title": title,
                    "source": source or "財經新聞",
                    "published": pub_fmt,
                    "url": link,
                })
        _NEWS_CACHE[key] = (now, items)
    except Exception:
        return []
    return items

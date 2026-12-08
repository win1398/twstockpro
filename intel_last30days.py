# -*- coding: utf-8 -*-
"""
模組 1：跨平台近 30 天真實社群情報引擎（整合 last30days 核心理念）
- 並行搜尋 Hacker News、Reddit、Polymarket 預測市場與 GitHub 熱門專案
- 依點讚數、評論數、市場成交量／機率加權評分，過濾低互動水文
- 全基礎資料源免費、免 API 金鑰即可運作
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import math
import requests


HEADERS = {
    "User-Agent": "OmniIntelHub/1.0 (Local-First Research Agent)"
}


def _fetch_hacker_news(query: str, days: int = 30, limit: int = 8) -> list[dict]:
    """透過 Hacker News Algolia API 搜尋近 N 天真實技術討論。"""
    since_ts = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    url = "https://hn.algolia.com/api/v1/search"
    params = {
        "query": query,
        "tags": "story",
        "numericFilters": f"created_at_i>{since_ts}",
        "hitsPerPage": limit * 2,
    }
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        hits = resp.json().get("hits", [])
        items = []
        for h in hits:
            points = h.get("points") or 0
            comments = h.get("num_comments") or 0
            if points < 5 and comments < 3:
                continue  # 過濾低互動雜訊
            score = round(math.log1p(points) * 15 + math.log1p(comments) * 10, 2)
            items.append({
                "source": "Hacker News",
                "title": h.get("title") or "(無標題)",
                "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                "discussion_url": f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                "points": points,
                "comments": comments,
                "signal_score": score,
                "created_at": (h.get("created_at") or "")[:10],
                "summary": f"點讚 {points}｜評論 {comments}",
            })
        items.sort(key=lambda x: x["signal_score"], reverse=True)
        return items[:limit]
    except Exception as exc:
        return [{"source": "Hacker News", "error": str(exc)}]


def _fetch_reddit(query: str, limit: int = 6) -> list[dict]:
    """透過 Reddit 公開 JSON 介面搜尋近一個月熱門討論。"""
    url = "https://www.reddit.com/search.json"
    params = {"q": query, "sort": "top", "t": "month", "limit": limit * 2}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        children = resp.json().get("data", {}).get("children", [])
        items = []
        for c in children:
            d = c.get("data", {})
            ups = d.get("ups") or 0
            comments = d.get("num_comments") or 0
            if ups < 10:
                continue
            score = round(math.log1p(ups) * 12 + math.log1p(comments) * 8, 2)
            created = datetime.fromtimestamp(d.get("created_utc", 0), tz=timezone.utc).strftime("%Y-%m-%d")
            items.append({
                "source": f"Reddit (r/{d.get('subreddit', 'all')})",
                "title": d.get("title") or "(無標題)",
                "url": f"https://www.reddit.com{d.get('permalink', '')}",
                "points": ups,
                "comments": comments,
                "signal_score": score,
                "created_at": created,
                "summary": f"贊同 {ups}｜評論 {comments}",
            })
        items.sort(key=lambda x: x["signal_score"], reverse=True)
        return items[:limit]
    except Exception as exc:
        return [{"source": "Reddit", "error": str(exc)}]


def _fetch_polymarket(query: str, limit: int = 5) -> list[dict]:
    """透過 Polymarket Gamma API 查詢預測市場真金白銀機率與成交量。"""
    url = "https://gamma-api.polymarket.com/public-search"
    params = {"q": query, "limit_per_type": limit}
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        events = resp.json().get("events", [])
        items = []
        for ev in events[:limit]:
            volume = float(ev.get("volume") or 0)
            slug = ev.get("slug") or ""
            markets = ev.get("markets") or []
            prob_text = ""
            if markets:
                m0 = markets[0]
                prices = m0.get("outcomePrices")
                if isinstance(prices, str):
                    try:
                        import json
                        arr = json.loads(prices)
                        if arr:
                            prob_text = f"主選項隱含機率 {float(arr[0]) * 100:.1f}%"
                    except Exception:
                        pass
            score = round(math.log1p(max(volume, 0)) * 9, 2)
            items.append({
                "source": "Polymarket 預測市場",
                "title": ev.get("title") or "(無標題)",
                "url": f"https://polymarket.com/event/{slug}" if slug else "https://polymarket.com",
                "points": int(volume),
                "comments": len(markets),
                "signal_score": score,
                "created_at": (ev.get("startDate") or "")[:10],
                "summary": f"成交量 ${volume:,.0f}" + (f"｜{prob_text}" if prob_text else ""),
            })
        items.sort(key=lambda x: x["signal_score"], reverse=True)
        return items[:limit]
    except Exception as exc:
        return [{"source": "Polymarket", "error": str(exc)}]


def _fetch_github_repos(query: str, days: int = 30, limit: int = 5) -> list[dict]:
    """搜尋 GitHub 近期活躍且高星數之相關開源專案。"""
    since_date = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    url = "https://api.github.com/search/repositories"
    params = {
        "q": f"{query} pushed:>={since_date}",
        "sort": "stars",
        "order": "desc",
        "per_page": limit,
    }
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=10)
        resp.raise_for_status()
        repos = resp.json().get("items", [])
        items = []
        for r in repos:
            stars = r.get("stargazers_count") or 0
            forks = r.get("forks_count") or 0
            score = round(math.log1p(stars) * 10 + math.log1p(forks) * 5, 2)
            items.append({
                "source": "GitHub 開源生態",
                "title": f"{r.get('full_name')} — {(r.get('description') or '')[:60]}",
                "url": r.get("html_url"),
                "points": stars,
                "comments": forks,
                "signal_score": score,
                "created_at": (r.get("pushed_at") or "")[:10],
                "summary": f"Stars {stars:,}｜Forks {forks:,}｜語言 {r.get('language') or 'N/A'}",
            })
        return items
    except Exception as exc:
        return [{"source": "GitHub", "error": str(exc)}]


def gather_last30days_intel(query: str, days: int = 30) -> dict:
    """並行彙整多平台近 30 天社群與市場情報。"""
    results = []
    errors = []
    tasks = {
        "hn": lambda: _fetch_hacker_news(query, days=days),
        "reddit": lambda: _fetch_reddit(query),
        "polymarket": lambda: _fetch_polymarket(query),
        "github": lambda: _fetch_github_repos(query, days=days),
    }

    with ThreadPoolExecutor(max_workers=4) as pool:
        future_map = {pool.submit(fn): name for name, fn in tasks.items()}
        for fut in as_completed(future_map):
            chunk = fut.result()
            for item in chunk:
                if "error" in item:
                    errors.append(item)
                else:
                    results.append(item)

    results.sort(key=lambda x: x.get("signal_score", 0), reverse=True)
    return {
        "query": query,
        "window_days": days,
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_signals": len(results),
        "items": results,
        "errors": errors,
    }

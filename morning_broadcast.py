# -*- coding: utf-8 -*-
"""
每日 08:30（台灣時間）早安美股盤前速報推播腳本
- 抓取昨晚費半 (^SOX)、那斯達克 (^IXIC)、台積電 ADR (TSM)、輝達 (NVDA)、蘋果 (AAPL) 收盤表現
- 準時在台股開盤前 30 分鐘推播給全體 LINE 好友
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
import os
from pathlib import Path

try:
    from stock_analyzer import analyze_stock, push_webhook_notification
except ImportError:
    from modules.stock_analyzer import analyze_stock, push_webhook_notification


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


US_WATCH = [
    ("^SOX", "費城半導體"),
    ("^IXIC", "那斯達克"),
    ("TSM", "台積電 ADR"),
    ("NVDA", "輝達"),
    ("AAPL", "蘋果"),
]


def main():
    _load_dotenv()
    tw_date = datetime.now(timezone(timedelta(hours=8))).strftime("%m/%d")

    def _fetch(pair):
        sym, label = pair
        st = analyze_stock(sym)
        if "error" in st:
            return None
        st["label"] = label
        return st

    with ThreadPoolExecutor(max_workers=5) as pool:
        rows = [r for r in pool.map(_fetch, US_WATCH) if r]

    lines = [f"早安！{tw_date} 台股開盤前，\n昨晚美股重點一次看 👇", ""]
    up_cnt = 0
    for r in rows:
        chg = r["daily_change_pct"]
        if chg >= 0:
            up_cnt += 1
        dot = "🔴" if chg >= 0 else "🟢"
        sign = "+" if chg >= 0 else ""
        lines.append(f"{dot} {r['label']}  {r['close']}（{sign}{chg}%）")

    mood = "昨晚科技股氣氛偏多，\n今天台股開盤有機會表現不錯！" if up_cnt >= 3 else "昨晚美股震盪偏弱，\n今天開盤記得留意支撐、別急著追高喔。"
    lines.append(f"\n💬 盤前小提醒：\n{mood}")
    lines.append("\n想查任何股票直接打股名就行！\n🌐 https://twstockpro.com")
    lines.append("\n※ 資料僅供參考，投資請自行評估風險。")

    res = push_webhook_notification("☀️ 早安！美股盤前速報", "\n".join(lines))
    print("MORNING_BROADCAST_RESULT:", res)


if __name__ == "__main__":
    main()

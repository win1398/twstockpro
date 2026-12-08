# -*- coding: utf-8 -*-
"""
每日 14:00（台灣時間）自動定時推播腳本：
抓取台灣加權大盤 (^TWII) 與台美股熱門 8 檔多空紅綠燈排行，
透過 LINE Messaging API Broadcast 準時發送給全體好友。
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


HOT_LIST = [
    ("2330.TW", "台積電"),
    ("2317.TW", "鴻海"),
    ("2454.TW", "聯發科"),
    ("0050.TW", "台灣50"),
    ("00878.TW", "國泰高股息"),
    ("NVDA", "輝達"),
    ("AAPL", "蘋果"),
    ("TSLA", "特斯拉"),
]


def main():
    _load_dotenv()
    tw_now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d %H:%M")
    twii = analyze_stock("^TWII")

    def _fetch(pair):
        sym, label = pair
        st = analyze_stock(sym)
        if "error" in st:
            return None
        st["label"] = label
        return st

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = [r for r in pool.map(_fetch, HOT_LIST) if r]
    rows.sort(key=lambda x: x["strategy_score"], reverse=True)

    lines = [f"⏰ 盤後推播時間：{tw_now} (台北時間)", ""]
    if "error" not in twii:
        sign = "+" if twii["daily_change_pct"] >= 0 else ""
        arrow = "🔺" if twii["daily_change_pct"] >= 0 else "🔻"
        lines.append(
            f"🇹🇼 【台股加權大盤 (^TWII)】\n"
            f"收盤：{twii['close']} {arrow}{sign}{twii['daily_change_pct']}%\n"
            f"評分：{twii['strategy_score']}分（{twii['stance']}）\n"
            f"20日支撐/壓力：{twii['support_20d']} / {twii['resistance_20d']}\n"
        )

    lines.append("🔥 【台美股熱門多空紅綠燈排行】")
    for idx, r in enumerate(rows, start=1):
        lamp = "🟢" if r["strategy_score"] >= 68 else ("🔴" if r["strategy_score"] <= 38 else "🟡")
        sign = "+" if r["daily_change_pct"] >= 0 else ""
        lines.append(f"{idx}. {lamp} {r['label']}({r['symbol']}) {r['close']} ({sign}{r['daily_change_pct']}%)｜{r['strategy_score']}分")

    lines.append("\n💡 直接在聊天室輸入「台積電」、「00878」或「自選」即可查詳細診斷！")
    lines.append("🌐 互動走勢圖（1天~5年拖拉）：https://twstockpro.com")
    lines.append("※ 以上資訊僅作技術學習與研究參考，不構成任何投資建議。")

    res = push_webhook_notification("📈 TWStockPro 每日盤後大盤＋熱門紅綠燈", "\n".join(lines))
    print("DAILY_BROADCAST_RESULT:", res)


if __name__ == "__main__":
    main()

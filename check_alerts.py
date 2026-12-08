# -*- coding: utf-8 -*-
"""
LINE 個人到價提醒自動巡檢腳本（由寶塔 Crontab 盤中每 5 分鐘自動執行）
- 檢查資料庫中尚未觸發的到價提醒，一到達目標價立刻 LINE Push 單獨通知該位用戶
"""

import os
from pathlib import Path
import requests

try:
    from stock_analyzer import analyze_stock, get_chinese_name
    from auto_ontology import AutoOntologyEngine
except ImportError:
    from modules.stock_analyzer import analyze_stock, get_chinese_name
    from modules.auto_ontology import AutoOntologyEngine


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


def main():
    _load_dotenv()
    token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
    site = os.getenv("SITE_DOMAIN", "https://twstockpro.com").rstrip("/")
    if not token:
        return

    engine = AutoOntologyEngine(BASE_DIR / "data/omni_hub.db", BASE_DIR / "data/ontology.json")
    alerts = engine.get_active_alerts()
    if not alerts:
        return

    price_cache: dict[str, dict] = {}
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    for al in alerts:
        sym = al["symbol"]
        if sym not in price_cache:
            st = analyze_stock(sym)
            if "error" not in st:
                price_cache[sym] = st
        st = price_cache.get(sym)
        if not st:
            continue

        cur_price = float(st["close"])
        target = float(al["target_price"])
        direction = al["direction"]
        hit = (direction == "above" and cur_price >= target) or (direction == "below" and cur_price <= target)
        if not hit:
            continue

        zh = get_chinese_name(sym, fallback=sym)
        dir_txt = "漲破" if direction == "above" else "跌破"
        msg = (
            f"🔔 到價提醒通知！\n\n"
            f"您設定的 {zh}（{sym}）\n"
            f"已{dir_txt}目標價 {target}！\n"
            f"目前最新價：{cur_price} {st['currency']}\n\n"
            f"點這裡馬上查看 K 棒與點位：\n{site}/stock/{sym}"
        )
        try:
            r = requests.post(
                "https://api.line.me/v2/bot/message/push",
                headers=headers,
                json={"to": al["user_id"], "messages": [{"type": "text", "text": msg}]},
                timeout=10,
            )
            if r.status_code == 200:
                engine.mark_alert_triggered(al["id"])
                print(f"Triggered alert #{al['id']} for {sym} @ {cur_price}")
        except Exception as exc:
            print(f"Alert push error #{al['id']}: {exc}")


if __name__ == "__main__":
    main()

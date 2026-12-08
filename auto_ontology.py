# -*- coding: utf-8 -*-
"""
模組 3：語義本體與口徑統一 SQL 防幻覺引擎（整合 NVIDIA Auto Ontology 核心理念）
- 自動建立本地 SQLite 資料倉儲並持久化每一次情報與行情快照
- 從表結構自動起草語義本體（Ontology Graph：實體、欄位、指標口徑公式）
- 執行查詢前先檢查指標是否定義於本體中：
  * 已定義 → 生成「統一、可核對的標準 SQL」並回傳執行結果
  * 未定義 → 觸發防幻覺澄清機制，明確提示缺失指標與現有可用口徑，絕不編造數據
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3


class AutoOntologyEngine:
    def __init__(self, db_path: str | Path, ontology_path: str | Path):
        self.db_path = Path(db_path)
        self.ontology_path = Path(ontology_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self.ontology = self.build_or_load_ontology()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stock_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    captured_at TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    trade_date TEXT NOT NULL,
                    close_price REAL NOT NULL,
                    daily_change_pct REAL NOT NULL,
                    ma5 REAL,
                    ma20 REAL,
                    ma60 REAL,
                    rsi14 REAL,
                    vol_annual_pct REAL,
                    strategy_score INTEGER NOT NULL,
                    stance TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS community_signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    captured_at TEXT NOT NULL,
                    query_topic TEXT NOT NULL,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    url TEXT,
                    points INTEGER DEFAULT 0,
                    comments INTEGER DEFAULT 0,
                    signal_score REAL NOT NULL,
                    created_at TEXT
                );

                CREATE TABLE IF NOT EXISTS verification_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    verified_at TEXT NOT NULL,
                    target TEXT NOT NULL,
                    total_checks INTEGER NOT NULL,
                    passed_checks INTEGER NOT NULL,
                    all_passed INTEGER NOT NULL,
                    details_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_watchlists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    added_at TEXT NOT NULL,
                    UNIQUE(user_id, symbol)
                );

                CREATE TABLE IF NOT EXISTS user_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    direction TEXT NOT NULL,
                    triggered INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    def add_alert(self, user_id: str, symbol: str, target_price: float, direction: str) -> int:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO user_alerts (user_id, symbol, target_price, direction, triggered, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (user_id, symbol.upper(), float(target_price), direction, now_iso),
            )
            return int(cur.lastrowid)

    def get_user_alerts(self, user_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, symbol, target_price, direction, created_at FROM user_alerts WHERE user_id = ? AND triggered = 0 ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_active_alerts(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, user_id, symbol, target_price, direction FROM user_alerts WHERE triggered = 0"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_alert(self, user_id: str, alert_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM user_alerts WHERE id = ? AND user_id = ?",
                (int(alert_id), user_id),
            )
            return cur.rowcount > 0

    def mark_alert_triggered(self, alert_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE user_alerts SET triggered = 1 WHERE id = ?", (int(alert_id),))

    def add_watchlist(self, user_id: str, symbol: str) -> list[str]:
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO user_watchlists (user_id, symbol, added_at) VALUES (?, ?, ?)",
                (user_id, symbol.upper(), now_iso),
            )
            rows = conn.execute(
                "SELECT symbol FROM user_watchlists WHERE user_id = ? ORDER BY id ASC", (user_id,)
            ).fetchall()
        return [r["symbol"] for r in rows]

    def remove_watchlist(self, user_id: str, symbol: str) -> list[str]:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM user_watchlists WHERE user_id = ? AND symbol = ?",
                (user_id, symbol.upper()),
            )
            rows = conn.execute(
                "SELECT symbol FROM user_watchlists WHERE user_id = ? ORDER BY id ASC", (user_id,)
            ).fetchall()
        return [r["symbol"] for r in rows]

    def get_watchlist(self, user_id: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT symbol FROM user_watchlists WHERE user_id = ? ORDER BY id ASC", (user_id,)
            ).fetchall()
        return [r["symbol"] for r in rows]

    def ingest_run(self, stock_reports: list[dict], intel_report: dict, verify_report: dict) -> None:
        """將當次執行的股票分析、社群情報與驗真稽核寫入統一倉儲。"""
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            for s in stock_reports:
                if "error" in s:
                    continue
                conn.execute(
                    """
                    INSERT INTO stock_snapshots (
                        captured_at, symbol, trade_date, close_price, daily_change_pct,
                        ma5, ma20, ma60, rsi14, vol_annual_pct, strategy_score, stance
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        now_iso, s["symbol"], s["trade_date"], s["close"], s["daily_change_pct"],
                        s.get("ma5"), s.get("ma20"), s.get("ma60"), s.get("rsi14"),
                        s.get("vol_annual_pct"), s["strategy_score"], s["stance"],
                    ),
                )

            topic = intel_report.get("query", "")
            for item in intel_report.get("items", []):
                conn.execute(
                    """
                    INSERT INTO community_signals (
                        captured_at, query_topic, source, title, url,
                        points, comments, signal_score, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        now_iso, topic, item.get("source", ""), item.get("title", ""),
                        item.get("url", ""), item.get("points", 0), item.get("comments", 0),
                        item.get("signal_score", 0.0), item.get("created_at", ""),
                    ),
                )

            conn.execute(
                """
                INSERT INTO verification_audit (
                    verified_at, target, total_checks, passed_checks, all_passed, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    now_iso,
                    verify_report.get("target", "omni_run"),
                    verify_report.get("total_checks", 0),
                    verify_report.get("passed_checks", 0),
                    1 if verify_report.get("all_passed") else 0,
                    json.dumps(verify_report.get("checks", []), ensure_ascii=False),
                ),
            )

    def build_or_load_ontology(self) -> dict:
        """自動掃描 SQLite Schema 並建構標準業務語義本體定義檔。"""
        entities = {}
        with self._connect() as conn:
            tables = [
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            for tbl in tables:
                cols = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                entities[tbl] = [
                    {"name": c["name"], "type": c["type"], "notnull": bool(c["notnull"])}
                    for c in cols
                ]

        ontology = {
            "version": "1.0.0",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "entities": entities,
            "relationships": [
                {"from": "stock_snapshots.symbol", "to": "community_signals.query_topic", "type": "relates_to_topic"},
                {"from": "stock_snapshots.symbol", "to": "verification_audit.target", "type": "verified_by"},
            ],
            "metrics": {
                "latest_stock_scores": {
                    "label": "各標的最新多策略綜合評分與收盤價",
                    "description": "依標的彙整最新一次收盤價、日漲跌幅、RSI14、波動率與策略評分",
                    "sql": (
                        "SELECT symbol, trade_date, close_price, daily_change_pct, rsi14, "
                        "vol_annual_pct, strategy_score, stance "
                        "FROM stock_snapshots "
                        "WHERE id IN (SELECT MAX(id) FROM stock_snapshots GROUP BY symbol) "
                        "ORDER BY strategy_score DESC;"
                    ),
                },
                "top_community_sources": {
                    "label": "近30天各平台社群情報熱度統計",
                    "description": "按平台統計訊號筆數、平均互動熱度與最高熱度分數",
                    "sql": (
                        "SELECT source, COUNT(*) AS signal_count, "
                        "ROUND(AVG(signal_score), 2) AS avg_score, "
                        "ROUND(MAX(signal_score), 2) AS max_score "
                        "FROM community_signals "
                        "GROUP BY source ORDER BY avg_score DESC;"
                    ),
                },
                "verification_pass_rate": {
                    "label": "形式化驗真歷史通過率",
                    "description": "統計形式化驗證核心累計檢查數與通過率百分比",
                    "sql": (
                        "SELECT COUNT(*) AS audit_runs, SUM(total_checks) AS total_checks, "
                        "SUM(passed_checks) AS passed_checks, "
                        "ROUND(100.0 * SUM(passed_checks) / NULLIF(SUM(total_checks), 0), 2) AS pass_rate_pct "
                        "FROM verification_audit;"
                    ),
                },
            },
        }
        self.ontology_path.write_text(json.dumps(ontology, ensure_ascii=False, indent=2), encoding="utf-8")
        return ontology

    def query_metric(self, metric_key: str) -> dict:
        """
        依語義本體統一口徑執行可核對 SQL。
        若查詢的指標不在本體定義內，觸發防幻覺澄清回應，不胡亂生成 SQL。
        """
        metrics = self.ontology.get("metrics", {})
        if metric_key not in metrics:
            return {
                "status": "CLARIFICATION_REQUIRED",
                "requested_metric": metric_key,
                "message": f"語義本體中未定義指標 `{metric_key}`，為防止數據口徑不一致或幻覺，請確認是否要新增本體定義，或改查下列已核准指標。",
                "available_metrics": {k: v["label"] for k, v in metrics.items()},
            }

        spec = metrics[metric_key]
        sql = spec["sql"]
        with self._connect() as conn:
            rows = [dict(r) for r in conn.execute(sql).fetchall()]
        return {
            "status": "VERIFIED_OK",
            "metric": metric_key,
            "label": spec["label"],
            "description": spec["description"],
            "sql": sql,
            "row_count": len(rows),
            "rows": rows,
        }

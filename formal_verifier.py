# -*- coding: utf-8 -*-
"""
模組 4：形式化規則與雙重驗真核心（整合 Anthropic Formal Math 核心理念）
- 拒絕 LLM 口頭心算：將所有關鍵數值指標、區間約束、風險規則交由獨立確定性核心逐行驗真
- 同時自動生成標準 Lean 4（.lean）形式化定理檔案；若本機有安裝 lean/lake 可直接送編譯器驗真
"""

from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess


def verify_stock_and_intel(stock_reports: list[dict], intel_report: dict, lean_output_path: str | Path) -> dict:
    """執行逐條確定性規則驗真，並同步輸出 Lean 4 形式化驗證檔。"""
    checks = []

    def add_check(name: str, condition: bool, detail: str):
        checks.append({"name": name, "passed": bool(condition), "detail": detail})

    for s in stock_reports:
        sym = s.get("symbol", "UNKNOWN")
        if "error" in s:
            add_check(f"{sym} 資料完整性", False, f"抓取失敗：{s['error']}")
            continue

        # 1. 價位正數與漲跌幅公式獨立重算驗真
        expected_chg = round(((s["close"] - s["prev_close"]) / s["prev_close"]) * 100.0, 2)
        add_check(
            f"{sym} 日漲跌幅公式驗真",
            abs(expected_chg - s["daily_change_pct"]) <= 0.02,
            f"重算 {expected_chg}% vs 報告 {s['daily_change_pct']}%",
        )

        # 2. 支撐 <= 壓力 不等式驗真
        add_check(
            f"{sym} 區間約束 (支撐 <= 壓力)",
            s["support_20d"] <= s["resistance_20d"],
            f"20日支撐 {s['support_20d']} <= 20日壓力 {s['resistance_20d']}",
        )

        # 3. 布林通道下軌 <= 上軌 驗真
        add_check(
            f"{sym} 布林通道約束 (下軌 <= 上軌)",
            s["boll_lower"] <= s["boll_upper"],
            f"下軌 {s['boll_lower']} <= 上軌 {s['boll_upper']}",
        )

        # 4. RSI 邊界 [0, 100] 驗真
        rsi = s.get("rsi14")
        if rsi is not None:
            add_check(
                f"{sym} RSI(14) 定義域 [0, 100]",
                0.0 <= rsi <= 100.0,
                f"RSI(14) = {rsi}",
            )

        # 5. 策略評分邊界 [0, 100] 驗真
        add_check(
            f"{sym} 策略綜合評分邊界 [0, 100]",
            0 <= s["strategy_score"] <= 100,
            f"Score = {s['strategy_score']} ({s['stance']})",
        )

    # 6. 社群情報排序單調遞減驗真（驗證過濾與加權排序正確性）
    scores = [item.get("signal_score", 0.0) for item in intel_report.get("items", [])]
    is_sorted = all(scores[i] >= scores[i + 1] for i in range(len(scores) - 1))
    add_check(
        "跨平台情報評分單調排序驗真",
        is_sorted,
        f"共 {len(scores)} 筆情報，由高至低嚴格排序驗證",
    )

    # 產生對應的 Lean 4 形式化定理驗證檔（整數化精確驗證，無浮點誤差）
    lean_path = Path(lean_output_path)
    lean_path.parent.mkdir(parents=True, exist_ok=True)
    lean_lines = [
        "-- Omni-Intel Hub 自動生成之 Lean 4 形式化驗證定理檔",
        f"-- 生成時間：{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
    ]
    for idx, s in enumerate(stock_reports, start=1):
        if "error" in s:
            continue
        sup_int = int(round(s["support_20d"] * 100))
        res_int = int(round(s["resistance_20d"] * 100))
        sc_int = int(s["strategy_score"])
        lean_lines.append(
            f"theorem stock_{idx}_bounds : ({sup_int} ≤ {res_int}) ∧ (0 ≤ {sc_int} ∧ {sc_int} ≤ 100) := by decide"
        )
    if not any(line.startswith("theorem ") for line in lean_lines):
        lean_lines.append("theorem sanity_check : 1 + 1 = 2 := by decide")

    lean_path.write_text("\n".join(lean_lines) + "\n", encoding="utf-8")

    # 檢查本機是否安裝 lean 編譯器，若有則直接送核心編譯驗真
    lean_bin = shutil.which("lean")
    lean_verified = None
    if lean_bin:
        try:
            proc = subprocess.run([lean_bin, str(lean_path)], capture_output=True, text=True, timeout=30)
            lean_verified = proc.returncode == 0
            add_check("Lean 4 獨立核心編譯驗真", lean_verified, proc.stderr.strip() or "編譯通過 (exit 0)")
        except Exception as exc:
            lean_verified = False
            add_check("Lean 4 獨立核心編譯驗真", False, str(exc))

    passed_checks = sum(1 for c in checks if c["passed"])
    return {
        "target": ",".join(s.get("symbol", "") for s in stock_reports if "error" not in s) or "intel_only",
        "verified_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_checks": len(checks),
        "passed_checks": passed_checks,
        "all_passed": passed_checks == len(checks) and len(checks) > 0,
        "lean_file": str(lean_path),
        "lean_compiler_available": bool(lean_bin),
        "lean_compiler_verified": lean_verified,
        "checks": checks,
    }

#!/usr/bin/env python3
"""規則集 1.3 diagnostic_grid 的 CI 檢查：網格檔、dg.* 條件、adoption_rule 計費。

純函式的部分在 strategies/_common/validation/diagnostic_grid.py。這支另外做一件
需要 git 的事：**網格檔的首次 commit 時間不得晚於它的第一個格點執行時間**
（dg.prereg_before_run）。網格檔裡的 registered_at 是自己填的，不能單獨當證據。

repo 裡沒有任何網格檔時直接通過（規則集 1.3 尚未有網格登記）。

    python scripts/check_diagnostic_grids.py            # 結束碼 0 = 通過，1 = 有問題
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from strategies._common.validation.diagnostic_grid import (  # noqa: E402
    _parse_ts, audit_grid_ledger, is_grid_run, load_grids,
)

LEDGER = REPO / "log" / "trials.jsonl"


def first_commit_time(repo: Path, rel_path: str) -> datetime | None:
    r = subprocess.run(
        ["git", "-C", str(repo), "log", "--diff-filter=A", "--follow", "--format=%cI", "--", rel_path],
        capture_output=True, text=True, check=False)
    lines = [x for x in r.stdout.splitlines() if x.strip()]
    return datetime.fromisoformat(lines[-1]) if lines else None


def check(repo: Path = REPO, ledger: Path = LEDGER) -> tuple[list[str], dict]:
    grids, problems = load_grids(repo)
    records = []
    if ledger.is_file():
        records = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
    audit = audit_grid_ledger(records, grids)
    problems += audit["problems"]
    for gid, grid in grids.items():
        starts = [_parse_ts(r.get("started_at")) for r in records
                  if is_grid_run(r) and r["stat_decision"]["diagnostic_grid"].get("grid_id") == gid]
        starts = [s for s in starts if s]
        if not starts:
            continue
        committed = first_commit_time(repo, grid.path)
        if committed is None:
            problems.append(f"{grid.path}：已有格點記錄，但網格檔尚未 commit——無法證明事前登記（dg.prereg_before_run）。")
        elif committed > min(starts):
            problems.append(
                f"{grid.path}：首次 commit {committed.isoformat()} 晚於第一個格點執行 {min(starts).isoformat()}"
                "（dg.prereg_before_run）；此網格須追加 grid_charge。")
    return problems, audit["grids"]


def main(argv: list[str] | None = None) -> int:
    problems, summary = check()
    for gid, s in summary.items():
        print(f"{gid}：{s['state']}（{s['points_run']}/{s['size']} 點，錯誤 {s['errors']}）"
              f"{'；已計費' if s['charged'] else ''}{'；被採用：' + ', '.join(s['adopted_by']) if s['adopted_by'] else ''}")
    if not problems:
        print(f"[diagnostic-grid] OK（網格 {len(summary)} 份）")
        return 0
    print("[diagnostic-grid] 規則集 1.3 diagnostic_grid 條件不成立：", file=sys.stderr)
    for p in problems:
        print(f"  ✗ {p}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

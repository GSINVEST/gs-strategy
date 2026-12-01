#!/usr/bin/env python3
"""執行一份已登記的診斷網格（規則集 1.3 diagnostic_grid）。

    python scripts/run_diagnostic_grid.py --grid tsmom_tx_mtx-g1            # 只列計畫（不需規則集已安裝）
    python scripts/run_diagnostic_grid.py --grid tsmom_tx_mtx-g1 --apply    # 逐點回測並寫 ledger／結果庫

--apply 前置：規則集 1.3 已安裝、網格檔已 commit 且未修改、ledger 對此網格無違規。
需要 zipline-tej、TEJAPI_KEY 與 tquant_future bundle（與 scripts/d1_perf_inputs.py 相同）。
結束碼：0 完成（含部分格點 error，會列出）；2 前置檢查拒絕；3 輸入錯誤。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from strategies._common.diagnostic_grid_run import (  # noqa: E402
    GridRunRefused, plan, run, zipline_backtest,
)
from strategies._common.results import default_path  # noqa: E402

LEDGER = REPO / "log" / "trials.jsonl"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--grid", required=True, help="grid_id，例如 tsmom_tx_mtx-g1")
    ap.add_argument("--apply", action="store_true", help="實際執行（預設只列計畫）")
    ap.add_argument("--retry-errors", action="store_true", help="重跑先前 status=error 的格點")
    ap.add_argument("--end", help="覆寫 config 的 end（只能更早，用於 bundle 資料不足時）")
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--results-db", type=Path, default=default_path(REPO))
    a = ap.parse_args(argv)
    try:
        p = plan(REPO, a.grid, a.ledger, end=a.end, require_ruleset=a.apply)
    except GridRunRefused as e:
        print(f"拒絕：{e}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as e:
        print(f"輸入錯誤：{e}", file=sys.stderr)
        return 3
    print(json.dumps({"grid": p.grid.grid_id, "strategy": p.grid.strategy, "size": p.grid.size,
                      "start": p.start, "end": p.end, "done": len(p.done), "errors": len(p.errors),
                      "pending": len(p.pending)}, ensure_ascii=False))
    if not a.apply:
        return 0
    counts = run(p, repo=REPO, ledger=a.ledger, results_db=a.results_db,
                 backtest=zipline_backtest(), retry_errors=a.retry_errors)
    print(json.dumps(counts, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""補記 2026-05 台灣期貨策略整合期間（M6–M21）跑過、但未進 ledger 的 selection trial。

背景（2026-11-30 查證）：
- tsmom_tx_mtx、vgrsi_tx、cubic_momentum_tx 的參數自 1412a97（2026-05-10）建立後從未變更，
  來源為論文原值或古典規格（各策略 README）。每支只在 M6（af396df，2026-05-11）跑過一次，
  各計 1 筆。
- xsmom_stkfut_rmt 在 M9–M21 依回測績效反覆改設定（閾值重校、ablation、long-only、
  beta 避險、擴大 universe、成本、分產業），共 18 個相異設定，各計 1 筆。
  作者自己在 M19 也列了 13 個「ablation budget」；本清單另加 M9 基線、M17 的 spread 8 ablation、
  M20 三個產業子集與 M21 sector_neutral，並把 M11 的 baseline_m10 與 M10 視為同一設定不重複計。
- 不計入：M16 walk-forward 三段（同一設定在子區間重算，沒有在設定之間做選擇）、
  M18／M19（在既有結果上做統計檢定）、2026-10 的 VVS 滑價實驗（成本模型診斷，結論是成本
  假設而非策略設定）。這三項的歸類由研究端於 2026-11-30 確認（gs-strategy#100）。

每筆記錄都是 stat_decision.backfill=true：只計 N，不夾帶任何檢定處方
（decision._audit_backfill 強制）。冪等：已存在的 trial_id 會跳過。

    python scripts/ledger_backfill_2026_11.py            # 只印將追加的記錄
    python scripts/ledger_backfill_2026_11.py --apply    # 追加到 log/trials.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LEDGER = REPO / "log" / "trials.jsonl"
RECORDED_AT = "2026-11-30T00:00:00+08:00"
BATCH = "backfill-2026-11-tx-integration"

BASIS_PARAM_FIXED = (
    "參數自 1412a97 建立後未變更（論文原值／古典規格，見 README）；M6 首次在 tquant_future 上回測並記錄績效，"
    "屬一次看過績效、可能被採用的嘗試，當時未記 ledger。"
)
BASIS_XSMOM = (
    "依前一版回測績效調整設定後重跑並記錄 CAGR／Sharpe，屬 selection；當時未記 ledger。"
)

# (trial 後綴, 策略, commit, 時間, 設定摘要, 出處文件)
TRIALS = [
    ("tsmom-m6", "tsmom_tx_mtx", "af396df", "2026-05-11T17:16:38+08:00",
     "12-1 TSMOM：lookback 252、skip 21、vol_com 60、target_vol 0.15", "docs/backtest-results-2026-05-11.md"),
    ("vgrsi-m6", "vgrsi_tx", "af396df", "2026-05-11T17:16:38+08:00",
     "VG-RSI：window 30、門檻 30/70（論文原值）", "docs/backtest-results-2026-05-11.md"),
    ("cubic-m6", "cubic_momentum_tx", "af396df", "2026-05-11T17:16:38+08:00",
     "cubic momentum：lookback 20、sigma_window 60、z_crit 1.5", "docs/backtest-results-2026-05-11.md"),
    ("xsmom-m9-baseline", "xsmom_stkfut_rmt", "79652c6", "2026-05-13T00:06:56+08:00",
     "30 檔股期、RMT 閾值 0.20/0.05（論文 G5 值）", "docs/backtest-results-2026-05-13-xsmom.md"),
    ("xsmom-m10-recal", "xsmom_stkfut_rmt", "c7ca015", "2026-05-14T00:03:44+08:00",
     "RMT 閾值重校為 0.058/0.045（30 檔 p75/p33）；M11 的 baseline_m10 與此相同，不重複計", "docs/progress-bt-integration.md"),
    ("xsmom-m11-no-hedge", "xsmom_stkfut_rmt", "ee70772", "2026-05-14T00:06:47+08:00",
     "ablation：hedge_with_tx=false", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m11-wide-decile", "xsmom_stkfut_rmt", "ee70772", "2026-05-14T00:06:47+08:00",
     "ablation：long/short decile 0.2", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m11-reverse", "xsmom_stkfut_rmt", "ee70772", "2026-05-14T00:06:47+08:00",
     "ablation：reverse_momentum=true", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m11-reverse-no-hedge", "xsmom_stkfut_rmt", "ee70772", "2026-05-14T00:06:47+08:00",
     "ablation：reverse_momentum=true、hedge_with_tx=false", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m12-long-only-mom", "xsmom_stkfut_rmt", "46707c3", "2026-05-14T00:09:57+08:00",
     "long_only=true", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m12-long-only-mom-wide", "xsmom_stkfut_rmt", "46707c3", "2026-05-14T00:09:57+08:00",
     "long_only=true、long_decile 0.2", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m12-long-only-reverse", "xsmom_stkfut_rmt", "46707c3", "2026-05-14T00:09:57+08:00",
     "long_only=true、reverse_momentum=true", "scripts/run_xsmom_ablation.py"),
    ("xsmom-m13-beta-hedge", "xsmom_stkfut_rmt", "d1df73a", "2026-05-19T00:06:32+08:00",
     "CAPM beta-neutral TX 避險（beta_window 60）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m14-universe-60", "xsmom_stkfut_rmt", "cdb6aca", "2026-05-20T00:06:08+08:00",
     "universe 30 → 60 檔股期", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m15-recal-60", "xsmom_stkfut_rmt", "1c5528c", "2026-05-21T00:03:21+08:00",
     "RMT 閾值重校為 0.049/0.037（60 檔 p75/p33）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m17-commission", "xsmom_stkfut_rmt", "6898a0d", "2026-05-23T00:09:53+08:00",
     "實際券商手續費（TX 150／MTX 60／股期 120 NTD 單邊）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m17-spread-8", "xsmom_stkfut_rmt", "6898a0d", "2026-05-23T00:09:53+08:00",
     "ablation：spread_points 6 → 8（未採用）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m20-tech", "xsmom_stkfut_rmt", "9498121", "2026-05-26T00:08:08+08:00",
     "產業子集 TECH 15 檔（min_universe 10）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m20-fin", "xsmom_stkfut_rmt", "9498121", "2026-05-26T00:08:08+08:00",
     "產業子集 FIN 12 檔（min_universe 10）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m20-trad", "xsmom_stkfut_rmt", "9498121", "2026-05-26T00:08:08+08:00",
     "產業子集 TRAD 33 檔（min_universe 10）", "docs/progress-xsmom-beta-hedge.md"),
    ("xsmom-m21-sector-neutral", "xsmom_stkfut_rmt", "0d33d44", "2026-05-27T00:09:38+08:00",
     "sector_neutral=true（分產業排序後合併）", "docs/progress-xsmom-beta-hedge.md"),
]


def build_records() -> list[dict]:
    out = []
    for suffix, strategy, commit, ts, summary, doc in TRIALS:
        basis = BASIS_PARAM_FIXED if strategy != "xsmom_stkfut_rmt" else BASIS_XSMOM
        out.append({
            "schema": "research-trial/v1",
            "trial_id": f"t-backfill-2026-05-{suffix}",
            "parent_trial_id": None,
            "repo": "gs-strategy",
            "level": "trial",
            "purpose": "selection",
            "strategy": strategy,
            "hypothesis": f"{strategy}：{summary}",
            "config_ref": f"strategies/{strategy}/config.yaml@{commit}",
            "state": "complete",
            "started_at": ts,
            "finished_at": ts,
            "recorded_at": RECORDED_AT,
            "disposition": "backfilled",
            "source_doc": doc,
            "stat_decision": {
                "ruleset_version": "1.2",
                "purpose": "selection",
                "delta_n": 1,
                "may_be_selected": False,
                "backfill": True,
                "batch": BATCH,
                "basis": basis,
                "evidence_refs": [f"commit {commit}", doc],
                "timestamp_note": "started_at／finished_at 取自記錄該結果的 commit 時間，不是回測實際執行時間。",
            },
        })
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="追加到 log/trials.jsonl（預設只印）")
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    a = ap.parse_args(argv)

    existing: set[str] = set()
    if a.ledger.is_file():
        for line in a.ledger.read_text(encoding="utf-8").splitlines():
            if line.strip():
                existing.add(json.loads(line).get("trial_id"))
    todo = [r for r in build_records() if r["trial_id"] not in existing]
    print(f"將追加 {len(todo)} 筆（已存在 {len(TRIALS) - len(todo)} 筆會跳過）", file=sys.stderr)
    if not a.apply:
        for r in todo:
            print(json.dumps(r, ensure_ascii=False))
        return 0
    text = a.ledger.read_text(encoding="utf-8") if a.ledger.is_file() else ""
    with a.ledger.open("a", encoding="utf-8") as fh:
        if text and not text.endswith("\n"):
            fh.write("\n")
        for r in todo:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

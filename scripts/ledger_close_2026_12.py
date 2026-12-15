"""把 xsmom_stkfut_rmt 與 llm_view_tx 的 selection trial 正式結案為 rejected（證偽／淘汰）。

依據（research-trial/v1 與 docs/spec/auto-research-funnel.md §2 L4、§4）：
- 判決三選一：可交易／繼續累積／證偽。「證偽」= 測過而且輸了，disposition 記 `rejected`；
  `excluded:` 只用於「從來不是候選」，兩者不可混用。
- trial 結案的寫法是追加一筆**同 trial_id** 的記錄（同 id 取最後一筆，見
  `decision.latest_by_trial_id`），帶 `disposition`、`why_abandoned`、`resurrect_when`。
  `stat_decision` 原樣照抄，所以 `delta_n` 不變、N 不變（audit_ledger 會擋 delta_n 下降）。
- 只追加、不改不刪（log/trials.jsonl 在 APPEND_ONLY_PATHS 內）。冪等：最後一筆已是 rejected 的跳過。

證據（每一句都有出處）：
- xsmom_stkfut_rmt：原成本模型下 M16 walk-forward 三段 Sharpe 全負（docs/progress-xsmom-beta-hedge.md
  「M16」），但該模型的固定 6 點滑價對個股期貨不適用；修正後零滑價 Sharpe 0.375、VVS 0.49
  （docs/experiments/2026-10-slippage-volatility-volume-share.md 後續驗證 C），仍弱。
- llm_view_tx：OOS 2025-11-07 → 2026-10-01 Sharpe 1.63，買進持有 2.58；N=2 時 DSR 0.84
  （docs/spec/compositional-research-workflow.md 實測表）。

    python scripts/ledger_close_2026_12.py            # 只印將追加的記錄
    python scripts/ledger_close_2026_12.py --apply    # 追加到 log/trials.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
LEDGER = REPO / "log" / "trials.jsonl"
CLOSED_AT = "2026-12-15T00:00:00+08:00"

CLOSURES = {
    "xsmom_stkfut_rmt": {
        "why_abandoned": (
            "證偽：18 個設定在原成本模型下全部負報酬，M16 walk-forward 三個 2 年子期間 Sharpe "
            "-3.580／-4.180／-3.151（docs/progress-xsmom-beta-hedge.md M16）。但這些數字建立在錯誤的"
            "固定 6 點滑價上（6 點套在個股期貨是價差的好幾個百分點）。修正後：零滑價淨報酬 +15.3%、"
            "Sharpe 0.375；VVS 滑價（加 NaN 守衛）淨報酬 20.1%、Sharpe 0.49；皆為 2020–2026 單一路徑"
            "（docs/experiments/2026-10-slippage-volatility-volume-share.md 後續驗證 C）。修正後仍弱，"
            "低於三支已被晉升閘門擋下的台指期策略（IS Sharpe 0.642–0.866，docs/backtest-results-2026-05-11.md），"
            "且個股期貨不在 dry run 範圍內（docs/spec/dryrun-observation-tier.md）。"
        ),
        "resurrect_when": (
            "先替個股期貨建好以價格百分比表達的價差模型與 NaN 成交量處理，再以新的 pre-registration "
            "提出新假說；在既有 18 個設定上再調參數不算，那是同一假說的第 19 次嘗試。"
        ),
        "source_doc": "docs/experiments/2026-10-slippage-volatility-volume-share.md",
    },
    "llm_view_tx": {
        "why_abandoned": (
            "證偽：OOS（2025-11-07 → 2026-10-01，218 日）Sharpe 1.63，輸給買進持有的 2.58；"
            "N=2 時 DSR 0.84，低於晉升門檻 0.95（docs/spec/compositional-research-workflow.md 實測表）。"
            "此後 N 已增至 23，DSR 只會更低。"
        ),
        "resurrect_when": (
            "模型知識截止日之後累積到足夠的乾淨樣本外期間（規則：≥ 60 日），且先寫好新的"
            "pre-registration（例如改成相對買進持有的超額報酬為目標）再重跑；此 PoC 驗證的是基礎設施，不是策略。"
        ),
        "source_doc": "docs/spec/compositional-research-workflow.md",
    },
}


def _strategy_of(rec: dict) -> str | None:
    if rec.get("strategy"):
        return rec["strategy"]
    # llm_view_tx 的兩筆由圖伺服器寫入，沒有 strategy 欄；以圖節點指紋辨識。
    fps = ((rec.get("graph_ref") or {}).get("snapshot") or {}).get("fingerprints") or {}
    if any(k.startswith("agent.llm_view") for k in fps):
        return "llm_view_tx"
    return None


def load(ledger: Path) -> list[dict]:
    if not ledger.is_file():
        return []
    return [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines() if l.strip()]


def build_records(records: list[dict]) -> list[dict]:
    latest: dict[str, dict] = {}
    for r in records:
        if r.get("trial_id"):
            latest[r["trial_id"]] = r
    out = []
    for tid, r in latest.items():
        sid = _strategy_of(r)
        if sid not in CLOSURES or r.get("purpose") != "selection":
            continue
        if r.get("disposition") == "rejected":
            continue  # 已結案
        c = CLOSURES[sid]
        rec = dict(r)
        rec.update({
            "strategy": sid,
            "disposition": "rejected",
            "why_abandoned": c["why_abandoned"],
            "resurrect_when": c["resurrect_when"],
            "closed_at": CLOSED_AT,
            "recorded_at": CLOSED_AT,
            "close_source_doc": c["source_doc"],
            "close_note": "依 scripts/ledger_close_2026_12.py 結案；stat_decision 原樣保留，N 不變。",
        })
        out.append(rec)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="追加到 log/trials.jsonl（預設只印）")
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    a = ap.parse_args(argv)
    todo = build_records(load(a.ledger))
    per: dict[str, int] = {}
    for r in todo:
        per[r["strategy"]] = per.get(r["strategy"], 0) + 1
    print(f"將追加 {len(todo)} 筆結案記錄：{per}", file=sys.stderr)
    if not a.apply:
        for r in todo:
            print(json.dumps({k: r[k] for k in ("trial_id", "strategy", "disposition")}, ensure_ascii=False))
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

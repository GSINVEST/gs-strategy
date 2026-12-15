"""2026-12 結案批次：把 xsmom_stkfut_rmt 與 llm_view_tx 記為 rejected。

結案只能改判斷（disposition），不能改 N：同 trial_id 追加、stat_decision 原樣保留。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import ledger_close_2026_12 as lc                         # noqa: E402
from scripts.triage_generated import count_existing_selection_trials  # noqa: E402
from strategies._common.validation.decision import audit_ledger, latest_by_trial_id  # noqa: E402

LEDGER = REPO / "log" / "trials.jsonl"


def _records():
    return lc.load(LEDGER)


def test_ledger_already_closed_and_idempotent():
    # 已套用到 log/trials.jsonl：再跑一次不會再追加任何記錄
    assert lc.build_records(_records()) == []


def test_closure_keeps_n_and_audit_clean():
    recs = _records()
    out = audit_ledger(recs)
    assert out["auditable"], out["problems"]
    assert out["n_selection_recomputed"] == count_existing_selection_trials(LEDGER) == 23


def test_target_strategies_all_rejected_with_reasons():
    latest = [r for r in latest_by_trial_id(_records()) if r.get("purpose") == "selection"]
    per = {}
    for r in latest:
        sid = lc._strategy_of(r)
        if sid in lc.CLOSURES:
            per[sid] = per.get(sid, 0) + 1
            assert r["disposition"] == "rejected"
            assert r["why_abandoned"] and r["resurrect_when"]
    assert per == {"xsmom_stkfut_rmt": 18, "llm_view_tx": 2}


def test_closure_on_fresh_ledger(tmp_path):
    base = {"schema": "research-trial/v1", "trial_id": "t-a", "purpose": "selection",
            "strategy": "xsmom_stkfut_rmt", "disposition": "backfilled",
            "stat_decision": {"ruleset_version": "1.2", "purpose": "selection", "delta_n": 1,
                              "may_be_selected": False, "backfill": True, "basis": "x",
                              "evidence_refs": ["commit abc"]}}
    other = dict(base, trial_id="t-b", strategy="vgrsi_tx")
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in (base, other)) + "\n", encoding="utf-8")
    assert lc.main(["--apply", "--ledger", str(p)]) == 0
    recs = lc.load(p)
    assert len(recs) == 3 and recs[-1]["trial_id"] == "t-a" and recs[-1]["disposition"] == "rejected"
    assert recs[-1]["stat_decision"] == base["stat_decision"]  # N 不變
    assert lc.build_records(recs) == []  # vgrsi_tx 不受影響、再跑不重複

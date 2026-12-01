"""補記（backfill）記錄的稽核規則，與 2026-11 台指期整合期補記批次的內容。

補記只能讓 N 變大。每個測試對應一種可以拿補記來作弊的方式：把 N 變小、把補記當成
可選用的試驗、事後編一份檢定處方、或沒有出處。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import ledger_backfill_2026_11 as bf                      # noqa: E402
from scripts.triage_generated import count_existing_selection_trials  # noqa: E402
from strategies._common.validation.decision import audit_ledger, audit_record  # noqa: E402


def _rec(**block_over):
    block = {"ruleset_version": "1.2", "purpose": "selection", "delta_n": 1,
             "may_be_selected": False, "backfill": True, "basis": "x",
             "evidence_refs": ["commit abc"]}
    block.update(block_over)
    return {"trial_id": "t-x", "purpose": "selection", "stat_decision": block}


def test_valid_backfill_passes_audit():
    assert audit_record(_rec()) == []


@pytest.mark.parametrize("over, needle", [
    ({"delta_n": 0}, "delta_n 必須為 1"),
    ({"delta_n": 2}, "delta_n 必須為 1"),
    ({"purpose": "diagnostic"}, "只能是 selection"),
    ({"may_be_selected": True}, "may_be_selected=false"),
    ({"may_be_selected": None}, "may_be_selected=false"),
    ({"decision_path": {"estimand": "sharpe"}}, "不得夾帶檢定處方"),
    ({"rule_id": "sr1-abc"}, "不得夾帶檢定處方"),
    ({"basis": ""}, "沒寫 basis"),
    ({"evidence_refs": []}, "缺 evidence_refs"),
    ({"evidence_refs": "commit abc"}, "缺 evidence_refs"),
])
def test_backfill_abuse_is_flagged(over, needle):
    problems = audit_record(_rec(**over))
    assert any(needle in p for p in problems), problems


def test_backfill_cannot_lower_existing_trial_n():
    # 先有一筆 delta_n=1 的 selection，再追加同 id 的補記想把它歸零 -> 兩道檢查都要抓到
    recs = [_rec(), _rec(delta_n=0)]
    out = audit_ledger(recs)
    assert not out["auditable"]
    assert any("從 1 降為 0" in p for p in out["problems"])


def test_batch_contents():
    recs = bf.build_records()
    ids = [r["trial_id"] for r in recs]
    assert len(ids) == len(set(ids)) == 21
    per = {}
    for r in recs:
        per[r["strategy"]] = per.get(r["strategy"], 0) + 1
    assert per == {"tsmom_tx_mtx": 1, "vgrsi_tx": 1, "cubic_momentum_tx": 1, "xsmom_stkfut_rmt": 18}
    for r in recs:
        assert audit_record(r) == [], r["trial_id"]
        assert r["stat_decision"]["evidence_refs"][0].startswith("commit ")


def test_every_evidence_doc_exists_in_repo():
    for r in bf.build_records():
        assert (REPO / r["source_doc"]).is_file(), r["source_doc"]


def test_apply_is_idempotent_and_append_only(tmp_path):
    ledger = tmp_path / "trials.jsonl"
    original = json.dumps({"trial_id": "old", "stat_decision": {"delta_n": 1}}) + "\n"
    ledger.write_text(original, encoding="utf-8")
    assert bf.main(["--apply", "--ledger", str(ledger)]) == 0
    once = ledger.read_text(encoding="utf-8")
    assert once.startswith(original)                       # 只在檔尾追加
    assert count_existing_selection_trials(ledger) == 1 + 21
    assert bf.main(["--apply", "--ledger", str(ledger)]) == 0
    assert ledger.read_text(encoding="utf-8") == once       # 第二次不重複追加


def test_repo_ledger_contains_batch_and_is_auditable():
    path = REPO / "log" / "trials.jsonl"
    recs = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    ids = {r.get("trial_id") for r in recs}
    assert {r["trial_id"] for r in bf.build_records()} <= ids
    assert audit_ledger(recs)["auditable"]

"""規則集 1.3 diagnostic_grid 的機制檢查。

每個測試對應一種「不擋就能悄悄作弊」的做法：事後改網格、跑網格外的點、讀封存窗、
先跑後登記、看完反應面改用鄰近較好的格點卻只記 +1、參數藏起來讓稽核判斷不了、
計費時少算格點數。
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import check_append_only as cao                         # noqa: E402
from scripts import check_diagnostic_grids as cdg                    # noqa: E402
from strategies._common.validation import diagnostic_grid as dg      # noqa: E402
from strategies._common.validation.decision import audit_ledger, audit_record  # noqa: E402

AXES = {"params.lookback": [126, 189, 252, 315, 378], "params.vol_com": [30, 45, 60, 75, 90]}
SEL = {"params.lookback": 252, "params.vol_com": 60}


def _spec(**over):
    s = {"schema": dg.SCHEMA, "grid_id": "tsmom-g1", "strategy": "tsmom_tx_mtx",
         "registered_at": "2026-12-01T00:00:00+08:00", "window": "full",
         "axes": copy.deepcopy(AXES), "selected_point": dict(SEL)}
    s.update(over)
    return s


def _write_grid(root: Path, spec=None, name="diagnostic_grid.yaml") -> Path:
    spec = spec or _spec()
    d = root / "strategies" / spec["strategy"]
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def _grids(root: Path):
    grids, problems = dg.load_grids(root)
    assert problems == []
    return grids


def _run(grid, point, i, *, ts="2026-12-02T00:00:00+08:00", sha=None, window="full", status="ok"):
    return {"trial_id": f"t-dg-{i}", "started_at": ts, "strategy": grid.strategy,
            "stat_decision": {"purpose": "diagnostic", "delta_n": 0, "no_statistical_claim": True,
                              "basis": f"diagnostic_grid {grid.grid_id}", "window": window,
                              "diagnostic_grid": {"grid_id": grid.grid_id, "grid_sha256": sha or grid.sha256,
                                                  "point": point, "status": status}}}


def _full_runs(grid, **kw):
    return [_run(grid, pt, i, **kw) for i, pt in enumerate(grid.points())]


def _selection(params, *, tid="t-sel", ts="2026-12-10T00:00:00+08:00", strategy="tsmom_tx_mtx"):
    rec = {"trial_id": tid, "started_at": ts, "strategy": strategy, "purpose": "selection",
           "stat_decision": {"purpose": "selection", "delta_n": 1, "no_statistical_claim": False}}
    if params is not None:
        rec["params"] = params
    return rec


def _charge(grid, *, delta=None, reason="adoption", tid="t-charge"):
    return {"trial_id": tid, "purpose": "selection",
            "stat_decision": {"purpose": "selection", "delta_n": grid.size if delta is None else delta,
                              "may_be_selected": False, "grid_charge": True, "grid_id": grid.grid_id,
                              "reason": reason, "triggered_by": "t-sel"}}


# --- 網格檔 ----------------------------------------------------------------

def test_valid_spec():
    assert dg.validate_grid_spec(_spec()) == []


@pytest.mark.parametrize("over, needle", [
    ({"selected_point": {"params.lookback": 126, "params.vol_com": 60}}, "邊緣"),
    ({"selected_point": {"params.lookback": 250, "params.vol_com": 60}}, "不在網格值內"),
    ({"selected_point": {"params.lookback": 252}}, "維度必須與 axes 完全相同"),
    ({"axes": {"a": [1, 2], "b": [1, 2, 3]}, "selected_point": {"a": 1, "b": 2}}, "至少要 3 個值"),
    ({"axes": {"a": [1, 2, 2], "b": [1, 2, 3]}, "selected_point": {"a": 2, "b": 2}}, "重複值"),
    ({"axes": {k: [1, 2, 3] for k in "abcd"}, "selected_point": {k: 2 for k in "abcd"}}, "上限 3"),
    ({"axes": {"a": list(range(8)), "b": list(range(8))}, "selected_point": {"a": 3, "b": 3}}, "超過上限 49"),
    ({"window": "lockbox"}, "dg.window"),
    ({"schema": "x"}, "schema"),
    ({"registered_at": "yesterday"}, "ISO"),
])
def test_invalid_specs(over, needle):
    problems = dg.validate_grid_spec(_spec(**over))
    assert any(needle in p for p in problems), problems


def test_grid_size_and_points():
    g = dg.Grid("g", "s", copy.deepcopy(AXES), dict(SEL), "2026-12-01T00:00:00+08:00", "full", "p", "h")
    assert g.size == 25 and len(g.points()) == 25
    assert g.contains({"params.lookback": 252.0, "params.vol_com": 60})     # 252 與 252.0 視為同值
    assert not g.contains({"params.lookback": 250, "params.vol_com": 60})


def test_load_grids_rejects_dir_mismatch_and_duplicates(tmp_path):
    p = _write_grid(tmp_path)
    (tmp_path / "strategies" / "other").mkdir()
    (tmp_path / "strategies" / "other" / "diagnostic_grid.yaml").write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
    _write_grid(tmp_path, name="diagnostic_grid-2.yaml")
    grids, problems = dg.load_grids(tmp_path)
    assert any("與所在目錄" in x for x in problems)
    assert any("重複" in x for x in problems)
    assert list(grids) == ["tsmom-g1"]


def test_constants_match_ruleset_13_when_present():
    rs = REPO / "strategies/_common/validation/rulesets"
    cands = [rs / "stat-ruleset-1.3.yaml", rs / "drafts" / "stat-ruleset-1.3.yaml"]
    path = next((c for c in cands if c.is_file()), None)
    if path is None:
        pytest.skip("規則集 1.3 尚未在此分支（見 gs-strategy#99）")
    p = yaml.safe_load(path.read_text(encoding="utf-8"))["diagnostic_grid"]["parameters"]
    assert (dg.G_CAP, dg.MIN_VALUES_PER_AXIS, dg.MAX_AXES) == (p["g_cap"], p["min_values_per_axis"], p["max_axes"])


# --- dg.* 條件 ---------------------------------------------------------------

def test_complete_clean_grid_passes_and_does_not_change_n(tmp_path):
    _write_grid(tmp_path)
    grid = _grids(tmp_path)["tsmom-g1"]
    recs = _full_runs(grid)
    out = audit_ledger(recs, repo_root=tmp_path)
    assert out["auditable"], out["problems"]
    assert out["n_selection_recomputed"] == 0
    s = out["diagnostic_grids"]["tsmom-g1"]
    assert s["state"] == "完整" and s["points_run"] == 25 and not s["charged"]


def test_incomplete_and_error_points_are_reported_not_failed(tmp_path):
    _write_grid(tmp_path)
    grid = _grids(tmp_path)["tsmom-g1"]
    recs = _full_runs(grid)[:-3]
    assert dg.audit_grid_ledger(recs, {"tsmom-g1": grid})["grids"]["tsmom-g1"]["state"] == "不完整"
    recs = _full_runs(grid)
    recs[0]["stat_decision"]["diagnostic_grid"]["status"] = "error"
    out = dg.audit_grid_ledger(recs, {"tsmom-g1": grid})
    assert out["problems"] == [] and out["grids"]["tsmom-g1"]["state"] == "有錯誤格點"


@pytest.mark.parametrize("mutate, needle", [
    (lambda r, g: r["stat_decision"]["diagnostic_grid"].update(grid_sha256="0" * 64), "grid_sha256"),
    (lambda r, g: r["stat_decision"]["diagnostic_grid"].update(point={"params.lookback": 250, "params.vol_com": 60}), "不在登記的網格內"),
    (lambda r, g: r["stat_decision"].update(window="lockbox"), "dg.window"),
    (lambda r, g: r.update(started_at="2026-11-30T00:00:00+08:00"), "早於網格登記時間"),
    (lambda r, g: r["stat_decision"].update(delta_n=1, purpose="selection"), "purpose=diagnostic"),
])
def test_violations_require_grid_charge(tmp_path, mutate, needle):
    _write_grid(tmp_path)
    grid = _grids(tmp_path)["tsmom-g1"]
    recs = _full_runs(grid)
    mutate(recs[3], grid)
    out = dg.audit_grid_ledger(recs, {"tsmom-g1": grid})
    assert any(needle in p for p in out["problems"]), out["problems"]
    assert any("必須追加 grid_charge" in p for p in out["problems"])
    # 違規本身仍會列出（不因計費而消失），但「缺計費」那一條要消失
    out2 = dg.audit_grid_ledger(recs + [_charge(grid, reason="violation")], {"tsmom-g1": grid})
    assert not any("必須追加 grid_charge" in p for p in out2["problems"])


def test_grid_run_pointing_to_unknown_grid(tmp_path):
    _write_grid(tmp_path)
    grid = _grids(tmp_path)["tsmom-g1"]
    rec = _run(grid, SEL, 0)
    rec["stat_decision"]["diagnostic_grid"]["grid_id"] = "nope"
    assert any("不存在" in p for p in dg.audit_grid_ledger([rec], {"tsmom-g1": grid})["problems"])


# --- adoption_rule -----------------------------------------------------------

@pytest.fixture
def ran(tmp_path):
    _write_grid(tmp_path)
    grid = _grids(tmp_path)["tsmom-g1"]
    return tmp_path, grid, _full_runs(grid)


def _grid_problems(out):
    # 測試用的 selection 記錄沒有附 decision_path（那是一般 selection 稽核的事，與網格無關）
    return [p for p in out["problems"] if "缺 decision_path" not in p]


def test_selection_at_selected_point_is_not_adoption(ran):
    root, grid, recs = ran
    out = audit_ledger(recs + [_selection({**SEL, "params.target_vol": 0.15})], repo_root=root)
    assert _grid_problems(out) == []
    assert out["n_selection_recomputed"] == 1


def test_adopting_neighbour_without_charge_fails(ran):
    root, grid, recs = ran
    out = audit_ledger(recs + [_selection({"params.lookback": 315, "params.vol_com": 60})], repo_root=root)
    assert not out["auditable"]
    assert any("被 ['t-sel'] 採用網格值" in p and "delta_n=25" in p for p in out["problems"])


def test_adopting_neighbour_with_charge_passes_and_adds_grid_size(ran):
    root, grid, recs = ran
    sel = _selection({"params.lookback": 315, "params.vol_com": 60})
    out = audit_ledger(recs + [sel, _charge(grid)], repo_root=root)
    assert _grid_problems(out) == []
    assert out["n_selection_recomputed"] == 1 + 25
    assert out["diagnostic_grids"]["tsmom-g1"]["adopted_by"] == ["t-sel"]


def test_one_axis_on_grid_is_enough_to_count_as_adoption(ran):
    root, grid, recs = ran
    # vol_com 不在網格上（70），但 lookback 用了非選用的格點值 -> 仍算採用
    out = dg.audit_grid_ledger(recs + [_selection({"params.lookback": 189, "params.vol_com": 70})], {"tsmom-g1": grid})
    assert out["grids"]["tsmom-g1"]["adopted_by"] == ["t-sel"]


def test_off_grid_values_are_not_adoption(ran):
    root, grid, recs = ran
    out = dg.audit_grid_ledger(recs + [_selection({"params.lookback": 200, "params.vol_com": 60})], {"tsmom-g1": grid})
    assert out["problems"] == [] and out["grids"]["tsmom-g1"]["adopted_by"] == []


def test_selection_before_grid_was_run_is_ignored(ran):
    root, grid, recs = ran
    early = _selection({"params.lookback": 315, "params.vol_com": 60}, ts="2026-11-01T00:00:00+08:00")
    assert dg.audit_grid_ledger(recs + [early], {"tsmom-g1": grid})["problems"] == []


def test_other_strategy_selection_is_ignored(ran):
    root, grid, recs = ran
    rec = _selection({"params.lookback": 315, "params.vol_com": 60}, strategy="vgrsi_tx")
    assert dg.audit_grid_ledger(recs + [rec], {"tsmom-g1": grid})["problems"] == []


def test_missing_params_fail_closed(ran):
    root, grid, recs = ran
    out = dg.audit_grid_ledger(recs + [_selection(None)], {"tsmom-g1": grid})
    assert any("無法判定是否採用網格值" in p for p in out["problems"])
    out = dg.audit_grid_ledger(recs + [_selection({"params.lookback": 252})], {"tsmom-g1": grid})
    assert any("無法判定是否採用網格值" in p for p in out["problems"])


def test_graph_record_params_are_read_as_node_dot_param(tmp_path):
    spec = _spec(strategy="llm_view_tx", grid_id="llm-g1",
                 axes={"backtest.train_days": [40, 60, 80], "agent.temperature": [0.0, 0.2, 0.4]},
                 selected_point={"backtest.train_days": 60, "agent.temperature": 0.2})
    _write_grid(tmp_path, spec)
    grid = _grids(tmp_path)["llm-g1"]
    recs = _full_runs(grid)
    graph_sel = {"trial_id": "t-graph", "started_at": "2026-12-10T00:00:00+08:00", "purpose": "selection",
                 "graph_ref": {"snapshot": {"graph": {"strategy": "llm_view_tx", "nodes": [
                     {"id": "backtest", "params": {"train_days": 80}},
                     {"id": "agent", "params": {"temperature": 0.2}}]}}},
                 "stat_decision": {"purpose": "selection", "delta_n": 1}}
    assert dg.record_params(graph_sel) == {"backtest.train_days": 80, "agent.temperature": 0.2}
    out = dg.audit_grid_ledger(recs + [graph_sel], {"llm-g1": grid})
    assert out["grids"]["llm-g1"]["adopted_by"] == ["t-graph"]


def test_backfill_and_charge_records_are_not_adoption_candidates(ran):
    root, grid, recs = ran
    bf = _selection({"params.lookback": 315, "params.vol_com": 60}, tid="t-bf")
    bf["stat_decision"]["backfill"] = True
    out = dg.audit_grid_ledger(recs + [bf, _charge(grid)], {"tsmom-g1": grid})
    assert out["grids"]["tsmom-g1"]["adopted_by"] == []


# --- grid_charge 記錄 ----------------------------------------------------------

def test_charge_with_wrong_size_fails(ran):
    root, grid, recs = ran
    out = dg.audit_grid_ledger(recs + [_charge(grid, delta=1)], {"tsmom-g1": grid})
    assert any("應等於網格格點數 25" in p for p in out["problems"])


def test_charge_for_unknown_grid_fails(ran):
    root, grid, recs = ran
    c = _charge(grid)
    c["stat_decision"]["grid_id"] = "nope"
    assert any("不存在的網格" in p for p in dg.audit_grid_ledger(recs + [c], {"tsmom-g1": grid})["problems"])


@pytest.mark.parametrize("over, needle", [
    ({"delta_n": 0}, "正整數"),
    ({"delta_n": True}, "正整數"),
    ({"purpose": "diagnostic"}, "必須是 selection"),
    ({"may_be_selected": True}, "may_be_selected=false"),
    ({"reason": "because"}, "reason"),
    ({"grid_id": None}, "缺 grid_id"),
    ({"triggered_by": None}, "缺 triggered_by"),
    ({"rule_id": "sr1-x"}, "不得夾帶"),
])
def test_charge_shape_is_audited_by_audit_record(over, needle):
    g = dg.Grid("g", "s", copy.deepcopy(AXES), dict(SEL), "2026-12-01T00:00:00+08:00", "full", "p", "h")
    c = _charge(g)
    c["stat_decision"].update(over)
    assert any(needle in p for p in audit_record(c))


def test_audit_ledger_without_repo_root_is_unchanged():
    out = audit_ledger([])
    assert set(out) == {"n_records", "n_selection_recomputed", "problems", "auditable"}


def test_real_repo_ledger_still_auditable_with_grid_audit():
    recs = [json.loads(x) for x in (REPO / "log/trials.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert audit_ledger(recs, repo_root=REPO)["auditable"]


# --- append-only hook 與 git 首次 commit 檢查 ------------------------------------

@pytest.mark.parametrize("path, frozen", [
    ("strategies/tsmom_tx_mtx/diagnostic_grid.yaml", True),
    ("strategies/tsmom_tx_mtx/diagnostic_grid-2.yaml", True),
    ("strategies/tsmom_tx_mtx/config.yaml", False),
    ("strategies/tsmom_tx_mtx/sub/diagnostic_grid.yaml", False),
    ("docs/diagnostic_grid.yaml", False),
])
def test_is_frozen_grid(path, frozen):
    assert cao.is_frozen_grid(path) is frozen


def _git(repo: Path, *args: str, env=None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          check=True, env=env).stdout


@pytest.fixture
def gitrepo(tmp_path, monkeypatch):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "log").mkdir()
    (tmp_path / "log" / "trials.jsonl").write_text("", encoding="utf-8")
    _write_grid(tmp_path)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "grid")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_append_only_blocks_grid_edit(gitrepo):
    p = gitrepo / "strategies/tsmom_tx_mtx/diagnostic_grid.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("378", "400"), encoding="utf-8")
    _git(gitrepo, "add", "-A")
    assert any("診斷網格檔不可修改" in v.kind for v in cao.check())


def test_append_only_allows_new_grid(gitrepo):
    _write_grid(gitrepo, _spec(grid_id="tsmom-g2"), name="diagnostic_grid-2.yaml")
    _git(gitrepo, "add", "-A")
    assert cao.check() == []


def test_ci_check_flags_grid_committed_after_first_run(gitrepo):
    grid = _grids(gitrepo)["tsmom-g1"]
    # 網格在 fixture 裡剛 commit（今天）；格點宣稱在 2026-12-02 之前就跑了 -> 假如 commit 晚於格點
    recs = [_run(grid, pt, i, ts="2000-01-02T00:00:00+08:00") for i, pt in enumerate(grid.points())]
    spec = _spec(registered_at="2000-01-01T00:00:00+08:00")
    (gitrepo / "log/trials.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    # registered_at 自填得很早，騙得過純函式檢查，騙不過 git
    p = gitrepo / "strategies/tsmom_tx_mtx/diagnostic_grid.yaml"
    p.unlink()
    _git(gitrepo, "add", "-A")
    _git(gitrepo, "commit", "-q", "-m", "drop")
    _write_grid(gitrepo, spec, name="diagnostic_grid-2.yaml")
    _git(gitrepo, "add", "-A")
    _git(gitrepo, "commit", "-q", "-m", "regrid")
    grid2 = _grids(gitrepo)["tsmom-g1"]
    recs = [_run(grid2, pt, i, ts="2000-01-02T00:00:00+08:00") for i, pt in enumerate(grid2.points())]
    (gitrepo / "log/trials.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    problems, summary = cdg.check(gitrepo, gitrepo / "log/trials.jsonl")
    assert any("首次 commit" in p and "dg.prereg_before_run" in p for p in problems), problems
    assert summary["tsmom-g1"]["state"] == "完整"


def test_ci_check_passes_without_grids(tmp_path):
    (tmp_path / "log").mkdir()
    problems, summary = cdg.check(tmp_path, tmp_path / "log/trials.jsonl")
    assert problems == [] and summary == {}

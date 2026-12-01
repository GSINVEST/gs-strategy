"""診斷網格執行工具：前置檢查一律拒絕、逐點記帳、冪等、錯誤照記，產出的 ledger 通過網格稽核。

回測以假函式代替（不需 zipline／TEJ）；真實回測只換掉 backtest 參數。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from strategies._common import diagnostic_grid_run as gr                  # noqa: E402
from strategies._common.dryrun.zl_adapter import apply_overrides          # noqa: E402
from strategies._common.validation import diagnostic_grid as dg           # noqa: E402
from strategies._common.validation.decision import audit_ledger, audit_record  # noqa: E402

AXES = {"params.lookback": [10, 20, 30], "params.z_crit": [1.0, 1.5, 2.0]}
SEL = {"params.lookback": 20, "params.z_crit": 1.5}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def _install_ruleset(root, status="installed"):
    d = root / "strategies/_common/validation/rulesets"
    d.mkdir(parents=True, exist_ok=True)
    (d / "stat-ruleset-1.3.yaml").write_text(yaml.safe_dump({"schema": "stat-ruleset/1", "version": "1.3",
                                                             "status": status}), encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    sdir = tmp_path / "strategies" / "toy"
    sdir.mkdir(parents=True)
    (sdir / "config.yaml").write_text(yaml.safe_dump({
        "start": "2020-01-01", "end": "2020-12-31", "capital_base": 1e6,
        "params": {"lookback": 20, "z_crit": 1.5, "sigma_window": 60}}), encoding="utf-8")
    (sdir / "diagnostic_grid.yaml").write_text(yaml.safe_dump({
        "schema": dg.SCHEMA, "grid_id": "toy-g1", "strategy": "toy",
        "registered_at": "2020-01-01T00:00:00+00:00", "window": "full",
        "axes": AXES, "selected_point": SEL}, allow_unicode=True), encoding="utf-8")
    _install_ruleset(tmp_path)
    (tmp_path / "log").mkdir()
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def _fake_backtest(fail_on=None, calls=None):
    dates = pd.bdate_range("2020-01-02", periods=60)

    def bt(strategy_dir, overrides, start, end):
        if calls is not None:
            calls.append(dict(overrides))
        if fail_on and all(overrides.get(k) == v for k, v in fail_on.items()):
            raise RuntimeError("boom")
        seed = int(overrides["params.lookback"] * 10 + overrides["params.z_crit"] * 10)
        return pd.Series(np.random.default_rng(seed).normal(0.0005, 0.01, len(dates)), index=dates)
    return bt


def _go(repo, **kw):
    ledger, db = repo / "log/trials.jsonl", repo / "data/backtests.sqlite"
    p = gr.plan(repo, "toy-g1", ledger)
    counts = gr.run(p, repo=repo, ledger=ledger, results_db=db, log=lambda s: None, **kw)
    return counts, ledger, db


def _ledger(path):
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# --- 前置檢查 -----------------------------------------------------------------

def test_refuses_when_ruleset_not_installed(repo):
    _install_ruleset(repo, status="adopted_not_installed")
    with pytest.raises(gr.GridRunRefused, match="尚未安裝"):
        gr.plan(repo, "toy-g1", repo / "log/trials.jsonl")
    # dry-run（require_ruleset=False）仍可列計畫
    assert len(gr.plan(repo, "toy-g1", repo / "log/trials.jsonl", require_ruleset=False).pending) == 9


def test_refuses_uncommitted_grid(repo):
    sdir = repo / "strategies" / "other"
    sdir.mkdir()
    (sdir / "config.yaml").write_text("start: '2020-01-01'\nend: '2020-12-31'\nparams: {a: 2}\n", encoding="utf-8")
    (sdir / "diagnostic_grid.yaml").write_text(yaml.safe_dump({
        "schema": dg.SCHEMA, "grid_id": "other-g1", "strategy": "other",
        "registered_at": "2020-01-01T00:00:00+00:00", "window": "full",
        "axes": {"params.a": [1, 2, 3]}, "selected_point": {"params.a": 2}}), encoding="utf-8")
    with pytest.raises(gr.GridRunRefused, match="尚未 commit"):
        gr.plan(repo, "other-g1", repo / "log/trials.jsonl")


def test_refuses_modified_grid(repo):
    p = repo / "strategies/toy/diagnostic_grid.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("2.0", "2.5"), encoding="utf-8")
    with pytest.raises(gr.GridRunRefused, match="與 HEAD 不同"):
        gr.plan(repo, "toy-g1", repo / "log/trials.jsonl")


def test_refuses_unknown_grid(repo):
    with pytest.raises(gr.GridRunRefused, match="不可用"):
        gr.plan(repo, "nope", repo / "log/trials.jsonl")


def test_refuses_when_ledger_already_has_violation(repo):
    grid = dg.load_grids(repo)[0]["toy-g1"]
    bad = gr._record(grid, {"params.lookback": 99, "params.z_crit": 1.5}, started="2021-01-01T00:00:00+00:00",
                     finished="2021-01-01T00:00:00+00:00", status="ok", error=None, metrics=None)
    (repo / "log/trials.jsonl").write_text(json.dumps(bad) + "\n", encoding="utf-8")
    with pytest.raises(gr.GridRunRefused, match="已有違規"):
        gr.plan(repo, "toy-g1", repo / "log/trials.jsonl")


# --- 執行 ---------------------------------------------------------------------

def test_full_run_writes_every_point_and_passes_grid_audit(repo):
    counts, ledger, db = _go(repo, backtest=_fake_backtest())
    assert counts == {"ran": 9, "ok": 9, "error": 0, "skipped": 0}
    recs = _ledger(ledger)
    assert len(recs) == 9 and all(audit_record(r) == [] for r in recs)
    out = audit_ledger(recs, repo_root=repo)
    assert out["auditable"], out["problems"]
    assert out["n_selection_recomputed"] == 0                       # 網格 ΔN=0
    assert out["diagnostic_grids"]["toy-g1"]["state"] == "完整"
    m = gr.grid_return_matrix(db, dg.load_grids(repo)[0]["toy-g1"])
    assert m.shape == (60, 9)


def test_rerun_is_idempotent(repo):
    calls = []
    _go(repo, backtest=_fake_backtest())
    counts, ledger, _ = _go(repo, backtest=_fake_backtest(calls=calls))
    assert counts["ran"] == 0 and counts["skipped"] == 9 and calls == []
    assert len(_ledger(ledger)) == 9


def test_errors_are_recorded_not_skipped_and_retry_only_on_request(repo):
    fail = {"params.lookback": 30, "params.z_crit": 2.0}
    counts, ledger, db = _go(repo, backtest=_fake_backtest(fail_on=fail))
    assert counts == {"ran": 9, "ok": 8, "error": 1, "skipped": 0}
    err = [r for r in _ledger(ledger) if r["stat_decision"]["diagnostic_grid"]["status"] == "error"]
    assert len(err) == 1 and "boom" in err[0]["stat_decision"]["diagnostic_grid"]["error"]
    assert audit_ledger(_ledger(ledger), repo_root=repo)["diagnostic_grids"]["toy-g1"]["state"] == "有錯誤格點"
    assert gr.grid_return_matrix(db, dg.load_grids(repo)[0]["toy-g1"]).shape[1] == 8
    calls = []
    counts, _, _ = _go(repo, backtest=_fake_backtest(calls=calls))
    assert counts["ran"] == 0 and calls == []                        # 不帶 retry 不重跑
    counts, ledger, _ = _go(repo, backtest=_fake_backtest(), retry_errors=True)
    assert counts == {"ran": 1, "ok": 1, "error": 0, "skipped": 8}
    out = audit_ledger(_ledger(ledger), repo_root=repo)
    assert out["auditable"] and out["diagnostic_grids"]["toy-g1"]["state"] == "完整"


def test_empty_returns_count_as_error(repo):
    counts, _, _ = _go(repo, backtest=lambda *a: pd.Series(dtype=float))
    assert counts["error"] == 9


def test_records_carry_sha_point_window_and_no_selection_claim(repo):
    _, ledger, _ = _go(repo, backtest=_fake_backtest())
    grid = dg.load_grids(repo)[0]["toy-g1"]
    for r in _ledger(ledger):
        b = r["stat_decision"]
        assert b["purpose"] == "diagnostic" and b["delta_n"] == 0 and b["may_be_selected"] is False
        assert b["diagnostic_grid"]["grid_sha256"] == grid.sha256 and b["window"] == "full"
        assert grid.contains(b["diagnostic_grid"]["point"])
        assert r["trial_id"] == gr.trial_id("toy-g1", b["diagnostic_grid"]["point"])


def test_adoption_after_run_is_caught(repo):
    _, ledger, _ = _go(repo, backtest=_fake_backtest())
    sel = {"trial_id": "t-sel", "started_at": "2099-01-01T00:00:00+00:00", "strategy": "toy",
           "purpose": "selection", "params": {"params.lookback": 30, "params.z_crit": 1.5},
           "stat_decision": {"purpose": "selection", "delta_n": 1}}
    out = dg.audit_grid_ledger(_ledger(ledger) + [sel], dg.load_grids(repo)[0])
    assert out["grids"]["toy-g1"]["adopted_by"] == ["t-sel"]
    assert any("必須追加 grid_charge（delta_n=9）" in p for p in out["problems"])


# --- 參數覆寫與真實網格 -----------------------------------------------------------

def test_apply_overrides_rejects_unknown_keys():
    cfg = {"params": {"lookback": 20}}
    assert apply_overrides(cfg, {"params.lookback": 30})["params"]["lookback"] == 30
    with pytest.raises(KeyError):
        apply_overrides({"params": {"lookback": 20}}, {"params.lookbak": 30})
    with pytest.raises(KeyError):
        apply_overrides({"params": {"lookback": 20}}, {"param.lookback": 30})


def test_every_registered_grid_point_maps_onto_its_real_config():
    grids, problems = dg.load_grids(REPO)
    assert problems == []
    for grid in grids.values():
        cfg = yaml.safe_load((REPO / "strategies" / grid.strategy / "config.yaml").read_text(encoding="utf-8"))
        for point in grid.points():
            apply_overrides(json.loads(json.dumps(cfg, default=str)), point)   # 拼錯鍵名會 KeyError
        # 選用點必須等於 config 現值（網格以現行參數為中心）
        for k, v in grid.selected_point.items():
            assert dg._eq(cfg["params"][k.split(".", 1)[1]], v), (grid.grid_id, k)


def test_cli_dry_run_works_and_apply_is_refused_until_ruleset_installed(tmp_path):
    from scripts import run_diagnostic_grid as cli
    assert cli.main(["--grid", "tsmom_tx_mtx-g1", "--ledger", str(tmp_path / "t.jsonl")]) == 0
    if not gr.ruleset_installed(REPO):
        assert cli.main(["--grid", "tsmom_tx_mtx-g1", "--apply", "--ledger", str(tmp_path / "t.jsonl"),
                         "--results-db", str(tmp_path / "r.sqlite")]) == 2
        assert not (tmp_path / "t.jsonl").exists()

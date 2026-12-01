"""selection 記錄帶參數：graph 執行寫進 ledger 的記錄要有 strategy 與 params.<name>，
規則集 1.3 的 adoption_rule 才判斷得了「有沒有採用診斷網格的非選用點」。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from strategies._common import selection_params as sp                       # noqa: E402
from strategies._common.graph.core import Context                            # noqa: E402
from strategies._common.graph.ledger import SelectionLedger                  # noqa: E402
from strategies._common.validation import diagnostic_grid as dg              # noqa: E402

TSMOM_GRAPH = json.loads((REPO / "strategies/tsmom_tx_mtx/graph.json").read_text(encoding="utf-8"))


# --- 正規化規則 ----------------------------------------------------------------

def test_composed_graph_maps_unique_config_names():
    graph = {"nodes": [{"id": "momentum", "params": {"lookback": 252, "skip": 21}},
                       {"id": "vol", "params": {"vol_com": 60, "extra": 1}},
                       {"id": "cost", "params": {"per_contract_cost": {"TX": 200}}}]}
    out = sp.from_composed_graph(graph, {"lookback", "skip", "vol_com", "per_contract_cost"})
    assert out == {"params.lookback": 252, "params.skip": 21, "params.vol_com": 60}   # 非純量不收、非 config 名不收


def test_composed_graph_conflicting_values_are_not_guessed():
    graph = {"nodes": [{"id": "a", "params": {"lookback": 20}}, {"id": "b", "params": {"lookback": 60}}]}
    assert sp.from_composed_graph(graph, {"lookback"}) == {}
    same = {"nodes": [{"id": "a", "params": {"lookback": 20}}, {"id": "b", "params": {"lookback": 20}}]}
    assert sp.from_composed_graph(same, {"lookback"}) == {"params.lookback": 20}


def test_composed_graph_does_not_fill_from_config():
    # graph 沒設 vol_com -> 不從 config 補（graph 沒設就是用 graph 的預設，不是 config 值）
    graph = {"strategy": "tsmom_tx_mtx", "nodes": [{"id": "m", "params": {"lookback": 189}}]}
    sid, params = sp.snapshot_for_graph_run({"graph": graph}, None, REPO)
    assert sid == "tsmom_tx_mtx" and params == {"params.lookback": 189}


def test_bundle_params_are_prefixed_scalars_only():
    assert sp.from_bundle_params({"window": 30, "roots": ["TX"], "cost": {"TX": 1}, "allow_short": False}) == \
        {"params.window": 30, "params.allow_short": False}


def test_pool_run_uses_bundle_meta():
    inputs = {"StrategyBundle": {"meta": {"id": "vgrsi_tx", "params": {"window": 25}},
                                 "window": {"strategy_id": "vgrsi_tx"}}}
    assert sp.snapshot_for_graph_run({"graph": {"nodes": []}}, inputs, REPO) == ("vgrsi_tx", {"params.window": 25})


def test_graph_without_config_yields_no_params():
    sid, params = sp.snapshot_for_graph_run({"graph": {"strategy": "llm_view_tx", "nodes": []}}, None, REPO)
    assert sid == "llm_view_tx" and params is None
    assert sp.snapshot_for_graph_run({"graph": {"nodes": []}}, None, REPO) == (None, None)


def test_real_tsmom_graph_covers_its_grid_axes_at_selected_point():
    grid = dg.load_grids(REPO)[0]["tsmom_tx_mtx-g1"]
    sid, params = sp.snapshot_for_graph_run({"graph": TSMOM_GRAPH}, None, REPO)
    assert sid == grid.strategy
    assert set(grid.axes) <= set(params)
    assert all(dg._eq(params[k], v) for k, v in grid.selected_point.items())


# --- 寫進 ledger 並接上 adoption_rule -------------------------------------------------

def _record(tmp_path, graph, key, inputs=None):
    ledger = tmp_path / "trials.jsonl"
    ctx = Context(backtest_key=key, services={"root": REPO})
    if inputs is not None:
        ctx.backtest_inputs = inputs
    snap = {"graph": graph, "fingerprints": {}}
    returns = pd.Series(np.random.default_rng(1).normal(0.001, 0.01, 300))
    assert SelectionLedger(ledger).record_success(key, snap, {"Returns": returns}, ctx)
    return [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()][-1]


def test_ledger_record_carries_strategy_and_params(tmp_path):
    rec = _record(tmp_path, TSMOM_GRAPH, "k1")
    assert rec["strategy"] == "tsmom_tx_mtx"
    assert rec["params"]["params.lookback"] == 252 and rec["params"]["params.vol_com"] == 60
    assert dg.record_params(rec) == rec["params"]          # 稽核讀到的就是這份


def test_ledger_record_for_pool_run(tmp_path):
    inputs = {"StrategyBundle": {"meta": {"id": "cubic_momentum_tx", "params": {"lookback": 15, "z_crit": 1.5}},
                                 "window": {"strategy_id": "cubic_momentum_tx"}}}
    rec = _record(tmp_path, {"nodes": []}, "k2", inputs)
    assert rec["strategy"] == "cubic_momentum_tx" and rec["params"] == {"params.lookback": 15, "params.z_crit": 1.5}


def _grid_runs(grid):
    return [{"trial_id": f"t-dg-{i}", "started_at": "2000-01-02T00:00:00+00:00", "strategy": grid.strategy,
             "stat_decision": {"purpose": "diagnostic", "delta_n": 0, "window": "full",
                               "diagnostic_grid": {"grid_id": grid.grid_id, "grid_sha256": grid.sha256,
                                                   "point": pt, "status": "ok"}}}
            for i, pt in enumerate(grid.points())]


def _grid():
    g = dg.load_grids(REPO)[0]["tsmom_tx_mtx-g1"]
    # 測試用：把登記時間挪早，讓合成的格點記錄落在登記之後
    return dg.Grid(**{**g.__dict__, "registered_at": "2000-01-01T00:00:00+00:00"})


def test_graph_run_at_selected_point_is_not_adoption(tmp_path):
    grid = _grid()
    rec = _record(tmp_path, TSMOM_GRAPH, "k3")
    out = dg.audit_grid_ledger(_grid_runs(grid) + [rec], {grid.grid_id: grid})
    assert out["problems"] == [] and out["grids"][grid.grid_id]["adopted_by"] == []


def test_graph_run_with_neighbour_lookback_is_caught(tmp_path):
    grid = _grid()
    g = copy.deepcopy(TSMOM_GRAPH)
    next(n for n in g["nodes"] if n["id"] == "momentum")["params"]["lookback"] = 315
    rec = _record(tmp_path, g, "k4")
    out = dg.audit_grid_ledger(_grid_runs(grid) + [rec], {grid.grid_id: grid})
    assert out["grids"][grid.grid_id]["adopted_by"] == [rec["trial_id"]]
    assert any("必須追加 grid_charge（delta_n=25）" in p for p in out["problems"])


def test_graph_run_with_ambiguous_params_fails_closed(tmp_path):
    grid = _grid()
    g = copy.deepcopy(TSMOM_GRAPH)
    g["nodes"].append({"id": "dup", "type": "x", "params": {"lookback": 126}})   # 兩個 lookback 值
    rec = _record(tmp_path, g, "k5")
    assert "params.lookback" not in rec["params"]
    out = dg.audit_grid_ledger(_grid_runs(grid) + [rec], {grid.grid_id: grid})
    assert any("無法判定是否採用網格值" in p for p in out["problems"])

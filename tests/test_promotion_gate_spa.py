"""閘門自算 SPA（D7）：有候選矩陣就由閘門跑 Hansen SPA，不再只收自行申報的 p 值。"""
from __future__ import annotations

import json

import numpy as np
import pytest

from strategies._common.promotion import checks, gate, rules
from strategies._common.promotion.schema import BLOCKED, OK, UNAVAILABLE
from strategies._common.validation.reality_check import hansens_spa


def _skilled(t=400, m=6, seed=3):
    """第 0 欄每期多 0.3%（t 約 6），其餘是零均值雜訊。"""
    rng = np.random.default_rng(seed)
    x = rng.normal(0.0, 0.01, (t, m))
    x[:, 0] += 0.003
    return x


def _junk(t=400, m=6, seed=4):
    """每欄都去均值後再減 0.05%：沒有任何候選的期望淨報酬大於 0。"""
    rng = np.random.default_rng(seed)
    x = rng.normal(0.0, 0.01, (t, m))
    return x - x.mean(axis=0) - 0.0005


def test_computed_spa_ok_for_skilled_candidate():
    res = checks.check_spa_computed(_skilled())
    assert res.status == OK and res.value < rules.SPA_ALPHA
    assert not res.self_declared
    assert "閘門自算 p_consistent" in res.detail


def test_computed_spa_blocked_for_junk_candidates():
    res = checks.check_spa_computed(_junk())
    assert res.status == BLOCKED and res.value >= rules.SPA_ALPHA
    assert not res.self_declared


def test_computed_spa_matches_reality_check_p_consistent():
    # 閘門不重寫統計：值必須等於直接呼叫 hansens_spa 的 p_consistent。
    m = _skilled()
    ref = hansens_spa(m, n_boot=rules.SPA_N_BOOT, mean_block=20.0,      # sqrt(400)
                      seed=rules.SPA_SEED)["p_consistent"]
    assert checks.check_spa_computed(m).value == pytest.approx(ref, abs=0)


def test_computed_spa_is_deterministic():
    a = checks.check_spa_computed(_skilled())
    b = checks.check_spa_computed(_skilled())
    assert a == b


def test_computed_spa_drops_nonfinite_rows_and_says_so():
    m = _skilled()
    m[5, 2] = np.nan
    m[9, 0] = np.inf
    res = checks.check_spa_computed(m)
    assert res.status == OK
    assert "剔除含缺值 2 期" in res.detail and "398 期" in res.detail


@pytest.mark.parametrize("bad", [None, np.zeros(50), np.zeros((50, 0))])
def test_computed_spa_unavailable_for_missing_or_malformed(bad):
    assert checks.check_spa_computed(bad).status == UNAVAILABLE


def test_computed_spa_unavailable_when_too_short():
    res = checks.check_spa_computed(_skilled(t=10))
    assert res.status == UNAVAILABLE and "少於" in res.detail


def test_resolve_prefers_computed_over_declared_even_if_declared_passes():
    # 自行申報 0.01 不能把明顯沒有優勢的候選池洗成通過。
    res = checks.resolve_spa(_junk(), 0.01)
    assert res.status == BLOCKED and not res.self_declared
    assert "另有自行申報 p=0.01，未採用" in res.detail


def test_resolve_prefers_computed_over_declared_even_if_declared_fails():
    res = checks.resolve_spa(_skilled(), 0.9)
    assert res.status == OK and not res.self_declared
    assert "未採用" in res.detail


def test_resolve_falls_back_to_declared_without_candidates():
    res = checks.resolve_spa(None, 0.01)
    assert res.status == OK and res.self_declared
    assert res == checks.check_spa(0.01)


def test_resolve_falls_back_to_declared_when_computation_impossible():
    res = checks.resolve_spa(_skilled(t=10), 0.01)
    assert res.status == OK and res.self_declared
    assert "閘門未能自算" in res.detail


def test_resolve_unavailable_when_neither():
    assert checks.resolve_spa(None, None).status == UNAVAILABLE


def _ledger(tmp_path, n=5):
    p = tmp_path / "trials.jsonl"
    p.write_text("\n".join(json.dumps({"stat_decision": {"delta_n": 1}}) for _ in range(n)) + "\n",
                 encoding="utf-8")
    return p


def _inputs(tmp_path, **kw):
    rng = np.random.default_rng(0)
    base = dict(
        strategy_id="s1",
        returns=rng.normal(0.002, 0.01, 500),
        ledger=_ledger(tmp_path),
        spa_candidates=_skilled(),
        stress_returns=np.full(300, 0.001),
        spa_p=None,
        external={n: 0 for n in gate.EXTERNAL_CHECKS},
    )
    base.update(kw)
    return gate.GateInputs(**base)


def _spa(report):
    return next(c for c in report.checks if c.name == "spa")


def test_gate_computes_spa_from_candidates(tmp_path):
    spa = _spa(gate.evaluate(_inputs(tmp_path)))
    assert spa.status == OK and not spa.self_declared


def test_gate_junk_candidates_block_despite_declared_p(tmp_path):
    rep = gate.evaluate(_inputs(tmp_path, spa_candidates=_junk(), spa_p=0.01))
    assert _spa(rep).status == BLOCKED and rep.verdict == "blocked"


def test_gate_report_carries_rules_version_2(tmp_path):
    assert gate.evaluate(_inputs(tmp_path)).to_dict()["rules_version"] == "2"


def test_n_boot_meets_ruleset_minimum():
    from strategies._common.validation.decision import load_ruleset
    for version in ("1.1", "1.2"):
        assert rules.SPA_N_BOOT >= load_ruleset(version)["bootstrap_spec"]["n_resamples_min"]


@pytest.mark.parametrize("n,hold,expected", [(400, 1, 20.0), (400, 30, 30.0), (100, 5, 10.0)])
def test_block_length_follows_ruleset(n, hold, expected):
    assert checks.spa_block_length(n, hold) == expected


def test_holding_period_changes_block_and_is_reported():
    a = checks.check_spa_computed(_skilled(), holding_periods=1)
    b = checks.check_spa_computed(_skilled(), holding_periods=40)
    assert "mean_block=20.00（持有期 1）" in a.detail
    assert "mean_block=40.00（持有期 40）" in b.detail


def test_invalid_holding_period_is_unavailable():
    assert checks.check_spa_computed(_skilled(), holding_periods=0).status == UNAVAILABLE


def test_gate_passes_holding_periods_through(tmp_path):
    spa = _spa(gate.evaluate(_inputs(tmp_path, holding_periods=25)))
    assert "持有期 25" in spa.detail


# --- PBO 的參數網格與 SPA 的競爭候選必須分開 ---------------------------------

def test_pbo_grid_alone_never_feeds_spa(tmp_path):
    # 只給參數網格（candidates）時，SPA 不得拿它來算：沒有 spa_candidates、也沒申報 → unavailable。
    rep = gate.evaluate(_inputs(tmp_path, candidates=_skilled(), spa_candidates=None, spa_p=None))
    assert _spa(rep).status == UNAVAILABLE
    assert next(c for c in rep.checks if c.name == "pbo").status != UNAVAILABLE


def test_strong_grid_neighbour_cannot_carry_spa(tmp_path):
    # 網格裡有一欄很強（_skilled 第 0 欄），但實際競爭者是一池爛策略：SPA 依競爭者判定為 blocked。
    rep = gate.evaluate(_inputs(tmp_path, candidates=_skilled(), spa_candidates=_junk()))
    assert _spa(rep).status == BLOCKED


def test_spa_falls_back_to_declared_when_only_grid_given(tmp_path):
    rep = gate.evaluate(_inputs(tmp_path, candidates=_skilled(), spa_candidates=None, spa_p=0.01))
    spa = _spa(rep)
    assert spa.status == OK and spa.self_declared


def test_report_binds_spa_candidates_digest(tmp_path):
    a = gate.evaluate(_inputs(tmp_path)).inputs_sha256
    b = gate.evaluate(_inputs(tmp_path, spa_candidates=_junk())).inputs_sha256
    assert a["spa_candidates"] and a["spa_candidates"] != b["spa_candidates"]
    assert a["candidates"] is None and b["candidates"] is None

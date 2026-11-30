"""stat-ruleset 1.3（已採用、未安裝）的結構測試。

草案的宣稱是「1.3 = 1.2 + 標頭宣告的五項變更，其餘逐項相等，且沒有任何門檻被放寬」。
這些測試把那句話變成機制：草案日後被手改時，凡是沒宣告的變動都會在這裡失敗。

另外兩件事必須成立，否則草案會被誤當成現行規則：
- 放在 rulesets/drafts/，decision.load_ruleset("1.3") 找不到它；
- webui 的規則集面板（讀 rulesets/ 目錄裡版本最新的檔）仍顯示 1.2。
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from strategies._common.validation.decision import RULESET_DIR, RulesetError, load_ruleset

DRAFT = RULESET_DIR / "drafts" / "stat-ruleset-1.3.yaml"


@pytest.fixture(scope="module")
def b():
    return yaml.safe_load(DRAFT.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def a():
    return load_ruleset("1.2")


def test_draft_identity(b):
    assert b["schema"] == "stat-ruleset/1"
    assert b["version"] == "1.3" and b["status"] == "adopted_not_installed"
    assert b["revises"]["version"] == "1.2"


def test_draft_is_not_loadable_as_current_ruleset():
    with pytest.raises(RulesetError):
        load_ruleset("1.3")


def test_webui_still_shows_installed_ruleset():
    from quant_crawler.webui import stat_tree
    assert stat_tree.ruleset_summary()["version"] == "1.2"
    assert not list(Path(RULESET_DIR).glob("stat-ruleset-1.3*.yaml"))


def test_declared_unchanged_sections_are_identical(a, b):
    for key in b["revises"]["unchanged"] + ["schema", "derived_from"]:
        assert a[key] == b[key], key


def test_only_declared_top_level_keys_added(a, b):
    assert set(b) - set(a) == {"status", "diagnostic_grid", "regime_labels", "previous_decisions"}
    assert set(a) - set(b) == set()


def test_n_accounting_not_loosened(a, b):
    na, nb = a["multiplicity"]["n_accounting"], b["multiplicity"]["n_accounting"]
    assert na["selection"] == nb["selection"] and na["screening"] == nb["screening"]
    assert na["rules"] == nb["rules"]
    da, db = dict(na["diagnostic"]), dict(nb["diagnostic"])
    assert db.pop("requires_preregistered_grid") is True
    assert da == db                                    # delta_n 0、不可被選用，皆不變


def test_thresholds_not_loosened(a, b):
    ta = {t["id"]: t for t in a["multiplicity"]["thresholds"]}
    tb = {t["id"]: t for t in b["multiplicity"]["thresholds"]}
    assert ta.keys() == tb.keys()
    for tid in ta:
        if tid != "thr.best_of_m":
            assert ta[tid] == tb[tid], tid
    assert ta["thr.best_of_m"]["rule"] == tb["thr.best_of_m"]["rule"] == "DSR > 0.95 且 PBO < 0.5"
    assert ta["thr.best_of_m"]["procedure"] == tb["thr.best_of_m"]["procedure"]
    sets = tb["thr.best_of_m"]["candidate_sets"]
    assert "多組參數設定" in sets["pbo"] and "不得以參數網格充當" in sets["spa"]
    other = {k: v for k, v in a["multiplicity"].items() if k not in ("n_accounting", "thresholds")}
    assert other == {k: v for k, v in b["multiplicity"].items() if k not in ("n_accounting", "thresholds")}


def test_diagnostic_grid_conditions_exact(b):
    ids = {c["id"] for c in b["diagnostic_grid"]["conditions"]}
    assert ids == {"dg.prereg_before_run", "dg.frozen_selected_point", "dg.complete_grid",
                   "dg.no_peek_adjust", "dg.window"}


def test_adoption_rule_charges_whole_grid(b):
    rule = b["diagnostic_grid"]["adoption_rule"]
    assert "N 追加 |G|" in rule["text"] and rule["applies_retroactively"] is True
    assert "N += |G|" in b["diagnostic_grid"]["violation"]


def test_grid_outputs_forbid_spa_and_best_point(b):
    forbidden = " ".join(b["diagnostic_grid"]["outputs"]["forbidden"])
    assert "SPA" in forbidden and "最好的格點" in forbidden


def test_grid_parameters_are_sane(b):
    p = b["diagnostic_grid"]["parameters"]
    assert p["min_values_per_axis"] >= 3          # 選用點須為內點，至少要 3 個值
    # 上限至少容得下「兩個參數各 5 值」這種最常用的網格，又不至於讓採用時的 N 追加失控
    assert 25 <= p["g_cap"] <= 100
    assert 1 <= p["max_axes"] <= 3


def test_regime_labels_are_causal_and_diagnostic_only(b):
    r = b["regime_labels"]
    assert r["causal"] is True and r["min_days_per_bucket"] >= 60
    assert len(r["buckets"]) == 4
    assert any("閘門" in f for f in r["forbidden"])


def test_disclosure_and_additions_are_supersets(a, b):
    assert set(a["disclosure_required"]) < set(b["disclosure_required"])
    assert set(a["additions"]) < set(b["additions"])
    for k in a["additions"]:
        assert a["additions"][k] == b["additions"][k], k


def test_previous_decisions_preserved(a, b):
    assert b["previous_decisions"] == a["decisions"]
    d = b["decisions"]
    assert d["date"] == "2026-11-30" and d["by"].startswith("使用者")
    assert "adopted" in d and "proposed" not in d
    assert b["diagnostic_grid"]["parameters"]["status"] == "adopted_2026-11-30"
    assert b["regime_labels"]["status"] == "adopted_2026-11-30"
    # 安裝前置仍未完成：採用不等於安裝
    assert any("dg.*" in x for x in d["still_open"])

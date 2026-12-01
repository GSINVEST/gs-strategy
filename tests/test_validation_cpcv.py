"""Tests for the CPCV split / path counts in strategies/_common/validation/cpcv.py."""
from __future__ import annotations

import importlib
import math
import sys
from pathlib import Path

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

cpcv = importlib.import_module("strategies._common.validation.cpcv")

SHAPES = [(6, 2), (5, 1), (8, 3), (10, 3), (4, 3)]


def _stitched_paths(n_samples: int, n_groups: int, n_test_groups: int) -> int:
    """Count complete backtest paths by actually assigning split forecasts.

    Independent of the closed form: walk the splits in order and give each
    tested group's forecast to the lowest-numbered path still missing that
    group (AFML ch. 12 path assembly). Every path must end up covering every
    group exactly once.
    """
    groups = np.array_split(np.arange(n_samples), n_groups)
    group_of = np.empty(n_samples, dtype=int)
    for g, blk in enumerate(groups):
        group_of[blk] = g
    filled: list[set[int]] = []
    for _, test_idx in cpcv.combinatorial_purged_splits(
        n_samples, n_groups=n_groups, n_test_groups=n_test_groups, embargo_pct=0.0
    ):
        for g in sorted(set(group_of[test_idx].tolist())):
            for path in filled:
                if g not in path:
                    path.add(g)
                    break
            else:
                filled.append({g})
    assert all(path == set(range(n_groups)) for path in filled)
    return len(filled)


@pytest.mark.parametrize("n_groups,n_test_groups", SHAPES)
def test_paths_match_stitched_paths(n_groups, n_test_groups):
    assert cpcv.n_cpcv_paths(n_groups, n_test_groups) == _stitched_paths(
        240, n_groups, n_test_groups
    )


@pytest.mark.parametrize("n_groups,n_test_groups", SHAPES)
def test_splits_match_generator_length(n_groups, n_test_groups):
    n = sum(
        1
        for _ in cpcv.combinatorial_purged_splits(
            240, n_groups=n_groups, n_test_groups=n_test_groups
        )
    )
    assert cpcv.n_cpcv_splits(n_groups, n_test_groups) == n


@pytest.mark.parametrize("n_groups,n_test_groups", SHAPES)
def test_paths_equal_k_over_n_times_splits(n_groups, n_test_groups):
    splits = cpcv.n_cpcv_splits(n_groups, n_test_groups)
    assert cpcv.n_cpcv_paths(n_groups, n_test_groups) * n_groups == n_test_groups * splits


def test_default_shape_is_five_paths_from_fifteen_splits():
    assert cpcv.n_cpcv_splits(6, 2) == 15
    assert cpcv.n_cpcv_paths(6, 2) == 5


def test_single_test_group_is_one_path():
    # k = 1 is plain purged K-fold: N splits stitch into a single path.
    assert cpcv.n_cpcv_splits(5, 1) == 5
    assert cpcv.n_cpcv_paths(5, 1) == 1


@pytest.mark.parametrize("fn", [cpcv.n_cpcv_paths, cpcv.n_cpcv_splits])
@pytest.mark.parametrize("n_groups,n_test_groups", [(6, 0), (6, 6), (6, 7), (6, -1)])
def test_invalid_shapes_raise(fn, n_groups, n_test_groups):
    with pytest.raises(ValueError):
        fn(n_groups, n_test_groups)


def test_generator_rejects_zero_test_groups():
    with pytest.raises(ValueError):
        next(cpcv.combinatorial_purged_splits(60, n_groups=6, n_test_groups=0))


def test_package_exports_both_counts():
    validation = importlib.import_module("strategies._common.validation")
    assert validation.n_cpcv_paths is cpcv.n_cpcv_paths
    assert validation.n_cpcv_splits is cpcv.n_cpcv_splits
    assert {"n_cpcv_paths", "n_cpcv_splits"} <= set(validation.__all__)
    assert math.comb(6, 2) == validation.n_cpcv_splits(6, 2)

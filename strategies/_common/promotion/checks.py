"""晉升閘門的各項檢查。全是純函式：同樣輸入必得同樣輸出，不讀檔、不連網。"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Sequence

import numpy as np

from strategies._common.validation.pbo import pbo
from strategies._common.validation.reality_check import MIN_OBS as SPA_MIN_OBS
from strategies._common.validation.reality_check import hansens_spa
from strategies._common.validation.sharpe import deflated_sharpe_ratio

from . import rules
from .schema import BLOCKED, OK, PROVISIONAL, UNAVAILABLE, CheckResult

SELF_DECLARED_NOTE = "（自行申報，閘門未驗證來源）"
MIN_RETURNS_FOR_DSR = 20   # 與 validation/report.py::build_report 的下限一致


def clean_returns(returns: Sequence[float]) -> np.ndarray:
    arr = np.asarray(list(returns), dtype=float)
    return arr[np.isfinite(arr)]


def check_sample(returns: Sequence[float]) -> CheckResult:
    n = int(clean_returns(returns).size)
    if n >= rules.N_OK:
        status = OK
    elif n >= rules.N_PROVISIONAL:
        status = PROVISIONAL
    else:
        status = BLOCKED
    return CheckResult(
        name="sample", status=status, value=float(n),
        threshold=f"n>={rules.N_OK} ok; n>={rules.N_PROVISIONAL} provisional",
        detail=f"有效觀測 {n} 筆",
    )


def check_dsr(returns: Sequence[float], n_trials: int) -> CheckResult:
    r = clean_returns(returns)
    threshold = f"DSR>{rules.DSR_MIN}"
    if r.size < MIN_RETURNS_FOR_DSR:
        return CheckResult("dsr", UNAVAILABLE, None, threshold,
                           f"觀測不足 {MIN_RETURNS_FOR_DSR} 筆，無法計算")
    value = float(deflated_sharpe_ratio(r, n_trials=max(int(n_trials), 1)))
    if not math.isfinite(value):
        return CheckResult("dsr", UNAVAILABLE, None, threshold, "DSR 非有限值")
    if n_trials < 2:
        return CheckResult("dsr", PROVISIONAL, value, threshold,
                           "n_trials=1，DSR 等於 PSR，未 deflate，不得當作未過擬合的依據")
    status = OK if value > rules.DSR_MIN else BLOCKED
    return CheckResult("dsr", status, value, threshold, f"n_trials={n_trials}")


def check_pbo(candidates: np.ndarray | None) -> CheckResult:
    threshold = f"PBO<{rules.PBO_MAX}"
    if candidates is None:
        return CheckResult("pbo", UNAVAILABLE, None, threshold, "未提供候選矩陣")
    m = np.asarray(candidates, dtype=float)
    if m.ndim != 2 or m.shape[1] < 2:
        return CheckResult("pbo", UNAVAILABLE, None, threshold,
                           "PBO 需要至少 2 個候選設定（T×N，N>=2）")
    value = float(pbo(m))
    if not math.isfinite(value):
        return CheckResult("pbo", UNAVAILABLE, None, threshold, "PBO 為 NaN")
    status = OK if value < rules.PBO_MAX else BLOCKED
    return CheckResult("pbo", status, value, threshold, f"候選數 {m.shape[1]}")


def check_cost_stress(stress_returns: Sequence[float] | None) -> CheckResult:
    threshold = "成本乘二後總報酬>0"
    if stress_returns is None:
        return CheckResult("cost_stress", UNAVAILABLE, None, threshold,
                           "未提供成本乘二的報酬序列")
    r = clean_returns(stress_returns)
    if r.size == 0:
        return CheckResult("cost_stress", UNAVAILABLE, None, threshold, "序列為空")
    total = float(np.prod(1.0 + r) - 1.0)
    status = OK if total > 0 else BLOCKED
    return CheckResult("cost_stress", status, total, threshold, "")


def check_spa(p_value: float | None) -> CheckResult:
    threshold = f"SPA p<{rules.SPA_ALPHA}"
    if p_value is None:
        return CheckResult("spa", UNAVAILABLE, None, threshold, "SPA／RC 未跑")
    p = float(p_value)
    if not (0.0 <= p <= 1.0):      # 含 NaN
        return CheckResult("spa", UNAVAILABLE, None, threshold,
                           f"p 值 {p_value!r} 不在 [0,1]，視為未提供" + SELF_DECLARED_NOTE, True)
    status = OK if p < rules.SPA_ALPHA else BLOCKED
    return CheckResult("spa", status, p, threshold, SELF_DECLARED_NOTE.strip(), True)


def spa_block_length(n_obs: int, holding_periods: int = 1) -> float:
    """規則集 bootstrap_spec 的 block_length = max(holding_periods, sqrt(n_eff))。

    n_eff 以剔除缺值後的期數近似（閘門拿不到更好的有效樣本估計）。
    """
    return float(max(int(holding_periods), math.sqrt(n_obs)))


def check_spa_computed(candidates: np.ndarray | None, holding_periods: int = 1) -> CheckResult:
    """由閘門自己對候選矩陣跑 Hansen SPA，取 ``p_consistent``（Hansen 2005 建議值）。

    候選矩陣是 T×M：每欄是一個**實際競爭晉升**的候選策略的逐期淨報酬（受評策略必須在內）。
    它不是 PBO 用的參數網格——那是同一策略的多組設定，拿來算 SPA 會讓弱的選用點搭網格
    其他點的便車過關。虛無假設為「沒有任何候選的期望淨報酬大於 0」（benchmark = 0，與
    run_disposition_study.py／run_mtf_gate.py 的用法相同）。含 NaN／inf 的期數
    整列剔除並寫進 detail，不補 0：補 0 會改變報酬分佈，且閘門無從判斷缺值的原因。

    bootstrap 參數依規則集 bootstrap_spec：stationary、``rules.SPA_N_BOOT``（>= 5000）次、
    平均區塊長 :func:`spa_block_length`；``holding_periods`` 是策略持有期（期數）。

    算不出來時回 ``unavailable``，由呼叫端決定是否改用自行申報的 p 值。
    """
    threshold = f"SPA p<{rules.SPA_ALPHA}"
    if candidates is None:
        return CheckResult("spa", UNAVAILABLE, None, threshold, "未提供候選矩陣")
    m = np.asarray(candidates, dtype=float)
    if m.ndim != 2 or m.shape[1] < 1:
        return CheckResult("spa", UNAVAILABLE, None, threshold, "候選矩陣須為 T×M（M>=1）")
    finite = np.isfinite(m).all(axis=1)
    dropped = int((~finite).sum())
    m = m[finite]
    if int(holding_periods) < 1:
        return CheckResult("spa", UNAVAILABLE, None, threshold, f"持有期 {holding_periods!r} 須 >= 1")
    if m.shape[0] < SPA_MIN_OBS:
        return CheckResult("spa", UNAVAILABLE, None, threshold,
                           f"剔除含缺值的 {dropped} 期後剩 {m.shape[0]} 期，少於 {SPA_MIN_OBS} 期，無法計算")
    block = spa_block_length(m.shape[0], holding_periods)
    res = hansens_spa(m, n_boot=rules.SPA_N_BOOT, mean_block=block, seed=rules.SPA_SEED)
    p = float(res["p_consistent"])
    if not math.isfinite(p):
        return CheckResult("spa", UNAVAILABLE, None, threshold, "SPA p 值非有限值")
    status = OK if p < rules.SPA_ALPHA else BLOCKED
    detail = (f"閘門自算 p_consistent；候選 {res['n_models']} 個、{res['n_obs']} 期"
              + (f"（剔除含缺值 {dropped} 期）" if dropped else "")
              + f"；參考 p_lower={res['p_lower']:.4f}、p_upper={res['p_upper']:.4f}"
              + f"；n_boot={rules.SPA_N_BOOT}、mean_block={block:.2f}（持有期 {int(holding_periods)}）、seed={rules.SPA_SEED}")
    return CheckResult("spa", status, p, threshold, detail)


def resolve_spa(candidates: np.ndarray | None, declared_p: float | None,
                holding_periods: int = 1) -> CheckResult:
    """SPA 的取值順序：閘門自算 > 自行申報 > unavailable。

    能自算時一律以自算為準；若同時有自行申報的 p 值，只寫進 detail 供比對，不採用
    （不論它比自算的寬或嚴）。不能自算時才退回自行申報，並註明自算失敗的原因。
    """
    computed = check_spa_computed(candidates, holding_periods)
    if computed.status != UNAVAILABLE:
        if declared_p is None:
            return computed
        return replace(computed, detail=computed.detail + f"；另有自行申報 p={declared_p!r}，未採用")
    declared = check_spa(declared_p)
    if candidates is None:
        return declared
    return replace(declared, detail=declared.detail + f"；閘門未能自算：{computed.detail}")


_EXIT_CODE_STATUS = {0: OK, 1: PROVISIONAL, 2: BLOCKED, 3: UNAVAILABLE}


def check_external(name: str, exit_code: int | None) -> CheckResult:
    """quant-backt-tools 的結束碼：0=PASS、1=WARN／INCONCLUSIVE、2=FAIL、3=輸入錯誤。"""
    threshold = "exit code 0"
    if exit_code is None:
        return CheckResult(name, UNAVAILABLE, None, threshold, "未執行")
    status = _EXIT_CODE_STATUS.get(int(exit_code))
    if status is None:
        return CheckResult(name, UNAVAILABLE, float(exit_code), threshold,
                           f"未知結束碼 {exit_code}" + SELF_DECLARED_NOTE, True)
    return CheckResult(name, status, float(exit_code), threshold,
                       SELF_DECLARED_NOTE.strip(), True)

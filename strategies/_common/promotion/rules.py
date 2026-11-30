"""晉升門檻。**只准向上收緊，不准下調**（決策樹 §7 第 4 條）。

改動任何數字都要同步改 tests/test_promotion_gate.py::test_thresholds_are_pinned。
"""
RULES_VERSION = "2"   # 2：有候選矩陣時 SPA 由閘門自算（不再只收自行申報的 p 值）

DSR_MIN = 0.95        # Bailey & López de Prado (2014)，與決策樹 best_of_M 一致
PBO_MAX = 0.5         # PBO 必須小於此值
N_OK = 250            # 有效觀測數達此值才算 ok（決策樹 §6 事件研究判決門檻）
N_PROVISIONAL = 50    # 達此值只算 provisional
SPA_ALPHA = 0.05      # Hansen SPA 的顯著水準

# 閘門自算 SPA 的 bootstrap 設定，依統計檢定規則集 bootstrap_spec：
#   method stationary、n_resamples_min 5000、block_length = max(holding_periods, sqrt(n_eff))。
# 區塊長由 checks.spa_block_length() 依實際期數與持有期算出，不在此寫死。
# 固定 seed 讓同一組輸入重算出同一個 p 值（報告可重現）。
SPA_N_BOOT = 5000
SPA_SEED = 0

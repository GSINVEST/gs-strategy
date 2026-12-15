# vgrsi_tx 重新篩選（N=23、真實資料 PBO／SPA）— 2026-12-15

> 結論：**blocked**（不得晉升，沒有人工覆寫）。擋下的是 DSR；PBO、SPA、成本壓測都通過。
> registry：`log/promotions.jsonl` 最後一筆（`lineage_id = d1-vgrsi_tx-2026-12-15`，`screening_count = 2`，`previous_verdict = blocked`）。

## 結果

| 檢查 | 2026-10-30（N=2） | 2026-12-15（N=23） | 門檻 |
|---|---|---|---|
| sample | ok，1533 筆 | ok，1533 筆 | n ≥ 250 |
| **DSR** | blocked，0.942 | **blocked，0.567** | > 0.95 |
| PBO | unavailable（未提供候選矩陣） | **ok，0.206**（45 個格點） | < 0.5 |
| cost_stress | ok，0.717 | ok，0.717 | 成本乘二後總報酬 > 0 |
| SPA | unavailable（未跑） | **ok，p_consistent 0.0076**（3 個候選、1533 期） | p < 0.05 |
| param_robustness／tail_scenarios／repro_audit／engine_parity | unavailable | unavailable（未執行） | exit code 0 |
| **verdict** | blocked | **blocked** | |

出處：兩筆 screened 事件的 `report.checks`。N=23 由閘門讀 `log/trials.jsonl` 得出（`count_existing_selection_trials`），45 筆網格記錄是 diagnostic（ΔN=0），重篩前後 N 都是 23，`audit_ledger` 無問題。

## 怎麼跑的

1. **診斷網格**：`scripts/run_diagnostic_grid.py --grid vgrsi_tx-g1 --apply`。網格 2026-11-30 登記（`strategies/vgrsi_tx/diagnostic_grid.yaml`，gs-strategy#102），window 5 值 × 下門檻 3 值 × 上門檻 3 值 = 45 點，45 點全部成功、0 error；每點一筆 ledger 記錄（`t-dg-vgrsi_tx-g1-*`）。區間 2020-01-01～2026-04-30（config 的樣本內）。
2. **perf／stress**：`scripts/d1_perf_inputs.py`（L1-1 成本；stress = 價差 12 點、手續費 ×2）。vgrsi 的報酬序列與壓力序列雜湊和 10-30 那次**完全相同**（`491100bd…`、`a970213e…`），代表序列可重現；框架版本記為 `zipline-tej 2.2.2+a6c73506f4d9`，data_snapshot 2026-11-18（bundle 最後一次 ingest）。
3. **SPA 候選**：實際競爭晉升的三支台指期策略 vgrsi_tx、tsmom_tx_mtx、cubic_momentum_tx 的 base 情境淨報酬，取三者共同日期 1533 期（2020-01-03～2026-04-30）。依規格 §7，參數網格不當 SPA 候選。
4. **閘門**：`scripts/promotion_gate.py evaluate`，`--candidates` 為 45 點網格矩陣（PBO），`--spa-candidates` 為上述 3 欄矩陣。

輸入檔不進版控，雜湊記在報告的 `inputs_sha256`：candidates `f556dc3c…`、spa_candidates `d56fcd18…`。

## 怎麼讀

- **DSR 從 0.942 掉到 0.567，完全是 N 從 2 變 23 的結果**（報酬序列沒變）。這正是補記 21 筆漏記 trial（gs-strategy#100）要揭露的事：10-30 時的 0.942 是在低估試驗次數下算的。
- **PBO 0.206 通過**：在 45 組參數裡依樣本內挑最好，過擬合機率不高（PBO 不直接說明參數面是高原還是尖峰，那要看各格點的分布）。依規則集 1.3，這份網格只能用來診斷，**不得據此改參數**。
- **SPA p 0.0076 通過，但意義有限**：虛無假設是「三個候選都沒有正的期望淨報酬」（benchmark = 0，規格 §7）。vgrsi 只做多不放空（網格檔註明 allow_short=false），而 2020–2026 台指期整體上漲；拒絕這個虛無假設只表示最好的候選期望淨報酬大於 0，不代表贏過買進持有。
- 四項外部檢查（quant-backt-tools）仍未執行；就算 DSR 過了，判定最多也是 conditional。

## 下一步（不在本 PR）

- vgrsi_tx 的現行設定在 N=23 下無法過 DSR；若要再嘗試，必須是新的 pre-registered 假說，而且會讓 N 再加一。
- tsmom_tx_mtx-g1、cubic_momentum_tx-g1 兩份網格仍「未執行」（`audit_ledger` 的 diagnostic_grids 段）；它們的 DSR 在 10-30 已低於 vgrsi，N=23 下只會更低，跑網格只會補上 PBO／SPA，不會改變 blocked。是否要跑由使用者決定。

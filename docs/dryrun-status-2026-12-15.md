# gs-strategy dry run 現況與決定（2026-12-15）

> **狀態：暫停（2026-12-15 使用者決定）。** 恢復條件：至少一支策略過晉升閘門（最新判定非 blocked）。

## 1. 現況（全部唯讀查得）

| 項目 | 結果 | 出處 |
|---|---|---|
| 本機 WSL 帳本 | 三支策略各 13 個 session（2026-11-02～11-18），其中 6 個 MISSING、7 個 OK；最後一個交易日 11-18 | `~/.local/share/gs-dryrun/dry_ledger.sqlite` 表 `dry_daily` |
| 排程 | WSL crontab 有兩條：gs-claude-config night-shift（每天 00:00，對 targets.conf 內的 repo 跑 /safe-yolo，gs-strategy 在清單內）與 gs-strategy `daily_refresh.sh`（每天 06:30，爬蟲與策略產生，腳本內沒有 dry run 步驟）。沒有 dry run 排程；Windows 排程也沒有 dry run 項目（`gs-strategy-graph-ui` 為 Disabled）；systemd user timer 只有 launchpadlib 清快取 | `crontab -l`、`grep dryrun scripts/daily_refresh.sh`、`Get-ScheduledTask`、`systemctl --user list-timers` |
| 上游資料 | `tquant_future` 日更排程 `gs-zipline-tej-bundle-daily` 目前 **Disabled**，最後一次執行 2026-11-18 18:00、結果 0；bundle 最後一次 ingest 目錄是 `2026-11-18T10;00;08` | `Get-ScheduledTask`、`~/.zipline/data/tquant_future` |
| 先前停擺 | 11-17 三支都因 `CONSECUTIVE_MISSING 3` 自動 PAUSED；11-19 由 Kevin 手動 RESUMED（理由：WSL 未開機導致 cron 漏跑） | 帳本 `dry_events` |
| kevin-2 上的另一份 | **待查**。SSH 失敗訊息是 `Host key verification failed`：主機回的 ED25519 指紋 `SHA256:hQX16r…87J0` 與 known_hosts 裡 `192.168.11.57` 的登記相符，但沒有以主機名 `kevin-2` 登記（Tailscale 位址 100.85.98.99 也沒登記）。補登 known_hosts 屬於安全設定，沒有代做 | `ssh -vv kevin-2` |

停擺時間點：dry run 帳本與 bundle 日更都停在 11-18，日更排程現在是 Disabled。誰、何時停用的，**查不到**。

## 2. cubic_momentum_tx 的 +77%

以同一份程式和 bundle 重放 11-02～11-18（base 情境），帳本上 7 個記帳日的權益與重放**分毫不差**，5,000,000 → 8,861,800 全是正常損益，**不是會計 bug**。

- 原因是槓桿加上大行情：2 口 TX 名目約 1,735 萬，是本金 500 萬的 3.47 倍；這 12 天 TX 平均每日漲跌約 3.0%，最大一天 −6.7%（11-16）；策略剛好幾個波段方向都對。這是運氣加槓桿，**不能當成績效證據**。
- 查到兩個只影響紀錄、不影響權益的 bug：
  1. 補跑日（MISSING 的 session）的成交沒寫進 `dry_fills`：`strategies/_common/dryrun/executor.py:223-224` 只寫成交日等於當天的成交。cubic 的 11-06 買 3 口、11-10 賣 2 口因此消失；`cum_spread` 卻有算進去（`executor.py:216-220`），兩者對不上。
  2. `daily_pnl` 是「今天 − 模擬裡前一天」（`executor.py:215`），缺漏日的損益不出現在任何一列。三支的 daily_pnl 加總都和權益變動對不上（cubic 927,000 vs 3,861,800）。
- 另一個資料問題：bundle 裡 TX202612 的到期日標成 11-18，與 TX202611 相同，所以換月沒觸發，−2 口一路持有到 11-18。11-18 是以收盤價計值還是最後結算價，未查證。

## 3. 選項（已決定，見第 4 節）

| 選項 | 內容 | 需要做的事 |
|---|---|---|
| A. 恢復並加停擺告警 | 重新開 bundle 日更與 dry run 排程，停擺時主動通知 | 開回 `gs-zipline-tej-bundle-daily`（要先查是誰、為什麼停用）、在主機補上 `dryrun_schedule.sh` 的排程、補一個「帳本 2 個交易日沒有新列就通知」的檢查（通知只起草、要你核准通道）、修上面兩個紀錄 bug 與 TX202612 到期日 |
| B. 宣告停止 | 三支策略都被晉升閘門擋下，dry run 只是 observing tier（觀察用），停掉把資源給找 alpha | 在 gs-pmo `launch.toml` 的 forward-sim 驗收項寫明停止與理由；帳本保留不刪 |
| C. 暫停到有策略過閘門 | 不刪排程設計，但等第一支策略 eligible／promoted 再恢復 | 同 B，但寫明恢復條件 |

我的建議是 C：現在跑的三支都是 blocked 的觀察用策略，前向觀察不會讓它們過閘門（閘門看的是 DSR／PBO／SPA），而維持排程本身要先解決 WSL 沒開機就漏跑、上游日更被停用兩個問題。等 vgrsi 重篩結果或新策略出現再恢復。

另外不論選哪個，kevin-2 那份是否還在跑都要先確認：需要你補登 known_hosts（例如在確認指紋 `SHA256:hQX16r+XC0MjeG//91mH6Oy2wITq5U1eI3GIcb/87J0` 無誤後執行 `ssh-keyscan -t ed25519 192.168.11.57`，把輸出那行的主機欄改成 `kevin-2,192.168.11.57` 加進 known_hosts），或直接在 kevin-2 上看 `wsl -d Straty-Kevin2 -- crontab -l`。

## 4. 決定（2026-12-15，使用者）

**選 C：暫停到有策略過閘門。**

- 現況維持：不恢復 dry run 排程，帳本保留不刪、不寫任何事件（dry run CLI 沒有手動 pause 指令，只有自動 PAUSED 與人工 resume；不為此直接改帳本）。
- **恢復條件**：至少一支策略過晉升閘門，即 `log/promotions.jsonl` 中該策略最新判定**非 blocked**（`eligible`，或 `conditional`；依規格 `conditional` 晉升須附簽註）。
- **恢復前必須先修的三個問題**：
  1. `strategies/_common/dryrun/executor.py:223-224`：補跑時跳過日（MISSING session）的成交沒有寫進 `dry_fills`。
  2. `strategies/_common/dryrun/executor.py:215`：`daily_pnl` 只算「今天 − 模擬裡前一天」，缺漏日的損益沒有入帳。
  3. bundle 中 TX202612 的到期日標成 2026-11-18（與 TX202611 相同），導致沒有換月。
- 恢復時另需：補上 dry run 排程與停擺告警（2 個交易日沒有新列就通知）；查明 `gs-zipline-tej-bundle-daily` 為何是 Disabled。
- 自動重啟風險：目前沒有任何會自動跑 dry run 的排程。唯一的間接風險是 night-shift 的 /safe-yolo 會在 gs-strategy 裡無人值守工作；本次只回報、未改 crontab。
- `tquant_future` bundle 日更屬於資料底座（M-data-backbone），不在這次暫停範圍；是否重新開啟另案決定。
- kevin-2 上的另一份是否還在跑：**待查**（SSH 不通，未補登 known_hosts）；若還在跑，依本決定應一併停止。

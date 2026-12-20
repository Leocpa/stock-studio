# V2 第三階段：盤中監控、Telegram（Dry Run）、排程

分支 `feature/v2`；沿用第二階段的 V2 初始值（非沿用舊規則）。本階段沒有任何下單程式碼，`orders_enabled` 永遠為 False。

## 新增檔案
| 檔案 | 用途 |
|---|---|
| `stockcore/v2/monitor.py` | 盤中監控引擎與狀態機（WATCH／NEAR／TRIGGERED／INVALIDATED／ABSTAIN／EXPIRED）|
| `stockcore/v2/notify.py` | Telegram 通知（預設 Dry Run）、訊息格式、系統錯誤限流 |
| `stockcore/v2/watchlist.py` | 讀 `config/watchlist_conditions.json`（範例：`config/watchlist_conditions.example.json`）|
| `stockcore/v2/jobs.py` | 七個排程工作、檔案鎖、交易日檢查、健康紀錄 |
| `stockcore/v2/cli.py` | `migrate`／`status`／`job <名稱>`／`calendar-sync` |
| `deploy/windows/install_v2_tasks.ps1`、`uninstall_v2_tasks.ps1` | Windows 工作排程器（`StockV2_` 開頭）|
| `tests/test_v2_monitor.py` | 32 項測試（含整日歷史回放、API 失敗、通知去重）|

修改：`db.py`（遷移 v2：`notify_throttle` 與索引；備份改為每次升級只備份一次）、`params.py`（`monitor`、`notify` 區段）、`.gitignore`、`install_autostart.ps1`（只加 UTF-8 BOM，讓 PowerShell 5.1 正確讀中文）。

## 盤中規則（均為 V2 初始值，可在 `params.py`／`config/v2_params.json` 調整）
- 09:00–09:15 只累積快照、不觸發；**09:15–10:30 且早於 13:00 才允許新進場訊號**；之後即使條件成立也只維持 WATCH（註明「不追價」）。
- 報價必須同時符合：來源標示即時、有成交價、成交日期為今日、時間差 ≤ 180 秒、時間不晚於系統時間 60 秒以上；否則 ABSTAIN，不評估。
- 日 K 只用「已完成」的（排除今日），最新一根距今超過 5 天、或少於 40 根 → ABSTAIN。
- 同時段量比＝今日累計量 ÷ 過去各日同一時間（±5 分）累計量平均；**歷史快照少於 5 日 → 不可計算 → 相關策略 ABSTAIN**。剛啟用時會有一段時間全部是 ABSTAIN，這是刻意的，不推估。
- NEAR 只更新狀態、不通知。TRIGGERED 之後現價 ≤ 停損 → INVALIDATED（通知一次，當日不再觸發）。
- 同一檔多策略同時成立：每個策略各記一筆事件，只發一則合併通知（主策略＝風報比最高）。
- 報價來源失敗：全部 ABSTAIN，系統錯誤通知每 30 分鐘最多一次。
- 即時報價每批 ≤ 50 檔（FinMind 2027-02 起的上限）。

## 排程（Windows 工作排程器）
| 時間（平日）| 工作 | 內容 |
|---|---|---|
| 07:00 | premarket | 檢查日 K 新鮮度、追蹤名單設定 |
| 08:00 | scan | 評分、日線策略評估（資料日＝最後完成日 K）|
| 08:20 | cards | 3 主攻＋3 備選卡片（同日只發一次）|
| 09:00，09:15–13:25 每 10 分鐘 | tick | 盤中監控；階段由程式判斷 |
| 18:00 | update_prices | 更新日 K 到資料庫 |
| 20:00 | report | 盤後報告、把未觸發的觀察狀態標 EXPIRED |
| 22:00 | chips | 更新法人買賣超 |
假日、颱風假由程式依 `config/tw_calendar.json` 略過（該年度休市表未載入 → 視為無法確認 → 不發訊號）。

### 安裝步驟
1. `python -m stockcore.v2.cli migrate`
2. 把 `config/watchlist_conditions.example.json` 複製為 `config/watchlist_conditions.json` 並修改。
3. 載入休市表：`python -m stockcore.v2.cli calendar-sync --year 2027`（解析格式尚未用真實回應驗證；請對照證交所公告，必要時手動編輯 `config/tw_calendar.json`，格式 `{"years":[2027],"holidays":["2027-01-01",…]}`）。
4. 先跑一次資料：`job update_prices`、`job chips`、`job scan`。
5. 先預覽排程：`powershell -ExecutionPolicy Bypass -File deploy\windows\install_v2_tasks.ps1 -WhatIf`；沒問題再去掉 `-WhatIf`。腳本只會覆蓋同名 `StockV2_*` 工作；發現別名的 V2 工作會停下來。
6. 檢查：`python -m stockcore.v2.cli status`；日誌在 `logs\v2.log`。
移除：`uninstall_v2_tasks.ps1`（不刪資料庫與日誌）。Linux 才用 crontab；Windows 不要同時建兩套。

### Telegram 設定
預設 Dry Run（只寫入 `notifications` 表，不對外送出）。要實際發送，在使用者環境變數設定 `TELEGRAM_MODE=live`、`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`，三者缺一就維持 Dry Run。金鑰不寫進程式、設定檔、資料庫、日誌；錯誤訊息會遮蔽 token。失敗最多重試 3 次。開啟 live 前，先看 Dry Run 的訊息內容（`SELECT message FROM notifications`）。

## 測試結果
- 全套 unittest 209 項、pytest（含瀏覽器）226 項全過；金鑰掃描乾淨。
- 本階段新增的驗收項目：非交易日與時段邊界、重複通知防護、報價過舊／非即時／來源失敗處理、同時段量比不足、整日歷史回放可重現、不下單掃描、Telegram 只連 api.telegram.org。

## 尚未完成／未驗證
- PowerShell 腳本沒有在 Windows 上實際執行過（本環境沒有 PowerShell）；請先用 `-WhatIf`。
- `calendar-sync` 的證交所休市表欄位格式未經真實回應驗證。
- Telegram 實際發送未測（本環境連不到 api.telegram.org，只用假傳輸測試）。
- 全市場掃描、成交金額前十、新增強勢股：目前掃描範圍＝名單的 `universe`；全市場需要全市場資料來源，尚未接入（卡片中顯示為空，不編造）。
- 基本面分數（營收年增、EPS、本益比分位）尚未接入資料庫，涵蓋率因此較低；籌碼分數需先跑過 `chips`。
- 融資融券資料表有建立但尚未寫入。
- 回測、風控（0.25%／2 筆／0.75%／連 2 損）接線、六個新分頁：第四階段。

## 還原
停用：執行 `uninstall_v2_tasks.ps1`；資料：刪除 `data/v2.sqlite`（升級前有 `.bak-v<版本>` 備份）；程式：`git checkout main`。

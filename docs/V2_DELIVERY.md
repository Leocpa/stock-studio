# Stock Skill Studio V2.0 交付文件

分支 `feature/v2`（從 `main` @ `d00876e` 分出）。**尚未上線**：穩定版 `index.html` 沒有被改動，V2 只在 `dev/index.html`。
所有 V2 門檻都是「V2 初始值（`origin=V2_DEFAULT`），非沿用舊規則」——原系統的 100 分四象限、3+3 規則、小哥布林籌碼條件、09:15–10:30 進場細則、原風險參數不在專案內，我看不到。若你有原檔，只需改 `config/v2_params.json`。
系統只做研究與通知，**沒有任何下單程式碼**，`orders_enabled` 永遠為 False（設定檔與環境變數都無法開啟）。

## 1. 功能清單（對照規格）
| 規格 | 狀態 | 位置 |
|---|---|---|
| 保留舊功能與介面 | 完成（舊測試全數通過；V1 核心不匯入 V2）| 舊檔未動，僅 `api.py` 新增 `/api/v2`、`build_web.py` 新增注入 |
| SMA5/10/20/60、RSI14、MACD、KD、DMI/ADX、布林、VWAP、Fib、Elliott | 沿用舊引擎（SMA5 維持簡單均線）；新增 A/D 線 | `indicators.py`、`v2/features.py` |
| 盤中真實 VWAP、同時段歷史量比 | **盤中 VWAP 未做**（沒有逐筆資料）；量比由累積快照計算，不足 5 日＝不可計算 | `v2/monitor.py` |
| 型態：W 底、M 頭、頭肩頂底、上升三角、箱型、旗形、楔形、趨勢、破底翻、假突破、KD／RSI 背離、小哥布林、布林擠壓 | 完成（量化條件；W/M/三角沿用舊 `structure.py`）| `v2/patterns.py` |
| 策略 A／B／C（啟停、參數、版本、資料完整性、多策略合併）| 完成 | `v2/strategies.py`、`v2/params.py` |
| 每日 3 主攻＋3 備選、固定追蹤名單 | 完成（名額不足不湊數）| `v2/scoring.py`、`jobs.job_cards` |
| 成交量前十、新增強勢股 | **未接入**（需全市場資料）；介面與卡片顯示為空 | — |
| 排程（07:00…22:00）、非交易日不發訊號 | 完成（Windows 工作排程器；未在 Windows 實測）| `v2/jobs.py`、`deploy/windows/install_v2_tasks.ps1` |
| 盤中監控引擎與狀態機 | 完成 | `v2/monitor.py`、`v2/watchlist.py` |
| 資料庫（含來源、交易日、取得／可用時間、狀態）| 完成（遷移 v1、v2）| `v2/db.py` |
| Telegram（預設 Dry Run、去重、限流）| 完成（實際發送未測）| `v2/notify.py` |
| 回測（成本、滑價、整張、樣本內外、分年／分趨勢、無前視）| 完成（僅日線規則）| `v2/backtest.py` |
| 風險管理（0.25%／2 筆／0.75%／連 2 損／跳空與假突破／低量）| 完成；只針對模擬計畫 | `v2/risk.py`、`strategies.risk_gates` |
| 六個新分頁 | 完成（唯讀，無任何下單或發送按鈕）| `web/v2.*`、`v2/views.py`、`/api/v2/*` |

## 2. 檔案清單
新增：`stockcore/v2/`（`__init__ params calendar features patterns strategies scoring db watchlist monitor notify risk backtest jobs views cli`）、`web/v2.css|html|js`、`deploy/windows/install_v2_tasks.ps1|uninstall_v2_tasks.ps1`、`config/watchlist_conditions.example.json`、`docs/V2_PHASE1_INVENTORY.md|V2_PHASE2.md|V2_PHASE3.md|V2_DELIVERY.md`、測試 `tests/test_v2*.py`、`tests/v2_data.py`、`tests/v2_seed.py`、`tests/web/test_v2_tabs.py`。
修改（皆為最小接線）：`stockcore/api.py`（新增 `/api/v2/*` 唯讀路由與 `v2_db` 參數）、`scripts/build_web.py`（注入六個分頁）、`dev/index.html`（建置結果）、`tests/web/fake_backend.py`、`.gitignore`、`deploy/windows/install_autostart.ps1`（只加 UTF-8 BOM）。
**未修改**：`index.html`（穩定版）、既有策略參數、既有評分權重、CSV、既有快取表。

## 3. 資料庫遷移
`python -m stockcore.v2.cli migrate`：建立／升級 `data/v2.sqlite`（可用 `STOCK_V2_DB` 指定）。冪等；升級前若檔案已存在，會先複製 `<db>.bak-v<目前版本>`。v1＝全部業務資料表；v2＝`notify_throttle` 與索引。不刪除任何既有表或 CSV。

## 4. 排程（Windows）
`powershell -ExecutionPolicy Bypass -File deploy\windows\install_v2_tasks.ps1 -WhatIf` 預覽，確認後去掉 `-WhatIf`。名稱 `StockV2_*`，重跑只覆蓋同名；偵測到別名的 V2 排程會停止。移除：`uninstall_v2_tasks.ps1`。詳見 `docs/V2_PHASE3.md`。

## 5. Telegram
預設 Dry Run。實際發送需同時設定環境變數 `TELEGRAM_MODE=live`、`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`；金鑰不進程式、設定檔、資料庫、日誌。

## 6. 測試結果
- unittest 241 項、pytest（含 Playwright 瀏覽器測試）268 項全過；`scripts/scan_secrets.py` 無金鑰。
- 驗收項目與測試對照：
  - 舊功能回歸：原有 132＋17 項全數通過。
  - 交易日與時段邊界：`test_v2.Calendar`、`test_v2_monitor.Gating`。
  - 指標正確性：`test_v2_accept.Indicators`（SMA5 為簡單平均、布林手算、A/D 手算）。
  - 重複通知防護：`test_v2_monitor`（去重、MERGED、Telegram 只送一次）、`test_v2.Database`。
  - 資料過舊／來源失敗：`test_v2_monitor.DataQuality`。
  - 回測可重現與無前視：`test_v2_backtest.Engine`。
  - 不產生下單請求：`test_v2.test_no_order_or_broker_code_in_repo`、`test_v2_accept.NoOrdersNoStrayNetwork`（整日回放期間禁止任何 urllib 請求）。
  - 六個分頁：`tests/web/test_v2_tabs.py`（含後端關閉、資料庫未建立、無下單按鈕）。

## 7. 尚未完成或未驗證（請特別注意）
1. **原系統規則不存在**於專案中，全部使用 V2 初始值。
2. PowerShell 腳本未在 Windows 實測；`calendar-sync`（證交所休市表）格式未經真實回應驗證；Telegram 實際發送未測；FinMind 即時快照（Sponsor）回應格式未經真實驗證。
3. 盤中 VWAP 不存在；同時段量比需累積 ≥5 日快照，之前盤中策略一律 ABSTAIN；盤中規則無法回測。
4. 全市場掃描、成交量前十、新增強勢股未接入；掃描範圍＝追蹤名單 `universe`。
5. 基本面分數與融資融券尚未寫入資料庫，評分涵蓋率偏低。
6. 回測：只含你提供的股票，無下市股 → 存活者偏誤；成本、滑價、成交假設為 V2 初始值；同日同碰停損與目標先算停損；單日虧損上限以前一日已實現虧損判斷。真實績效需要你自己的歷史資料跑過後才有數字，目前沒有任何真實股票的回測結果。
7. 風控的「單日虧損」「連續虧損」在盤中以計畫風險估算（每次停損＝0.25%），不是實際損益；沒有模擬本金設定時不顯示部位大小。
8. 未做：Linux crontab 範本（規格只要求 Windows 優先）。

## 8. 上線與還原
- 上線（需你說「上線」）：`python scripts/build_web.py --promote`，再推送 `main`。後端另外需：`pull` 後執行 `python -m stockcore.v2.cli migrate`，再裝排程。
- 還原：`git checkout main`（或 `backup/before-v2`，指向 V2 前的 `d00876e`；標籤 `v1.0-before-v2`）；停用排程 `uninstall_v2_tasks.ps1`；刪除 `data/v2.sqlite`（`.bak-v<版本>` 為升級前備份）。V1 功能不依賴 V2，所以只刪 V2 資料即回到原狀。

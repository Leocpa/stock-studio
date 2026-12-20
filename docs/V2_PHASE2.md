# V2 第二階段：策略、評分、交易日曆與資料庫（`stockcore/v2/`）

分支 `feature/v2`；還原點：分支 `backup/before-v2`（指向 `d00876e`）。本階段只新增檔案，未改動既有策略參數與既有評分權重。

## 重要聲明
- 原系統的「100 分四象限評分、3+3 規則、小哥布林籌碼條件、09:15–10:30 進場規則、原風險參數」不在目前 repo 內，**無法沿用**。
- 本階段所有門檻皆為「V2 初始值」（`origin = V2_DEFAULT`），集中在 `stockcore/v2/params.py`，可用環境變數 `V2_PARAMS` 或 `config/v2_params.json` 覆寫；每個結果都帶參數雜湊以利重現。
- `execution.orders_enabled` 永遠被強制為 False；程式內沒有任何下單／券商程式碼（有測試掃描）。

## 模組
| 檔案 | 內容 |
|---|---|
| `params.py` | 全部可調參數、載入與雜湊 |
| `calendar.py` | 交易日曆（True/False/None，年度未載入則不產生訊號）、時段判斷（盤前／觀察／進場／僅風控／收盤檢查）|
| `features.py` | A/D 線、轉折點、背離（yes/no/na）、相對量、百分位 |
| `patterns.py` | 趨勢狀態、頭肩頂底、箱型、旗形、楔形、破底翻、假突破、KD/RSI 背離、布林擠壓、小哥布林（V2 初始值）|
| `strategies.py` | 策略 A 波動壓縮突破、B 超跌反彈、C A/D 多頭背離；每條件 pass/fail/na；風險閘門；多策略合併 |
| `scoring.py` | 技術 30／籌碼 20／基本面 20／量價 30，風險扣分上限 30；缺資料不灌水；涵蓋率不足 → ABSTAIN；3 主攻 + 3 備選不湊數 |
| `db.py` | SQLite 遷移 v1（含來源／交易日／取得時間／可用時間／資料狀態欄位）、訊號去重、通知不重送 |

## 狀態規則
全部條件通過 → `TRIGGERED`；有無法計算者且無未通過 → `ABSTAIN`；恰一條未通過 → `NEAR`；其餘 `WATCH`。風險閘門（跳空 > 5%、量不足、近期假突破）會把 TRIGGERED 降級。盤中模式需呼叫端提供「同時段量比」，沒有就標「不可計算」並 ABSTAIN。

## 測試
`tests/test_v2.py`（45 項，用人工構造價格序列）；全套 `unittest` 177 項、`pytest`（含 Playwright）194 項皆通過；`scripts/scan_secrets.py` 無金鑰。

## 尚未驗證／未完成
- TWSE 休市表格式解析（`parse_twse_holidays`）只用假資料測，未對真實回應驗證（本環境連不到該站）。
- 盤中 VWAP、同時段歷史量比需累積快照，目前一律「不可計算」。
- 盤中規則無法回測（缺盤中歷史資料）。
- 排程、監控狀態機、Telegram（Dry Run）、回測引擎、六個新分頁：第三、四階段。

## 還原
`git checkout main`（或 `backup/before-v2`）即回到 V2 之前；V2 資料庫是獨立檔 `data/v2.sqlite`，刪除即可，不影響既有快取。

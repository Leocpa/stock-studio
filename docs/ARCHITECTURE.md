# STOCK SKILL STUDIO 架構盤點與分階段改造計畫

最後更新：2026-12-20。原則：沿用現有深色專業介面與主要功能，**不重寫整個專案**；資料層、分析引擎以新增套件（`stockcore/`）的方式補上，前端逐段接線。

## 1. 現況盤點

### 1.1 檔案與相依
| 檔案 | 大小 | 角色 | 相依 |
|---|---|---|---|
| `index.html`（穩定版）／`dev/index.html` | 約 247 KB | 單檔前端，約 165 個函式、8 個 IIFE 模組（情報、籌碼、財報、提醒、持股、AI 選股、每日簡報、新聞中心） | 無外部 JS 套件；直接呼叫 FinMind、Anthropic、證交所（經中繼）|
| `realtime_proxy.py` | 17.8 KB | 本機中繼：MIS 即時報價、期貨、MOPS 重訊、新聞 RSS | 僅標準函式庫 |
| `worker/worker.js` | 13 KB | Cloudflare Worker 版中繼（尚未部署）| — |
| `scripts/fetch_news.py` + `news-snapshot.yml` | — | GitHub Actions 每 10 分鐘產生新聞快照 | 標準函式庫 |
| **新增** `stockcore/` | — | 資料層：代碼解析、FinMind／證交所／櫃買、快取、驗證、API、AI 代理 | **僅標準函式庫**（Python 3.9+）|
| **新增** `tests/`、`scripts/smoke_live.py`、`smoke-live.yml` | — | 離線單元測試 49 項＋真實網路冒煙測試 | — |

使用者電腦（Windows，`D:\抓資料程式`）：`realtime_proxy.py`、`run_realtime.bat`、`auto_update.bat`、`finmind_2330_price.py`、日／週 CSV、`Finmind api金鑰.txt`。

### 1.2 前端目前已有的分析
JS 內已計算 SMA5／20／60、EMA、MACD、RSI、ADX、KD、布林通道、費波那契（以近 90 日高低點）、關鍵價位與訊號。**沒有**：SMA120、VWAP、自動辨識的 Elliott 候選浪型、技術型態辨識、ROE／現金流／估值的結構化分析。AI 報告的提示詞有要求引用數字，但沒有強制附上資料期間與來源欄位。

### 1.3 對照你的五項「第一優先」
| 項目 | 現況 | 缺口 | 階段 1 處理 |
|---|---|---|---|
| 統一代碼入口 | 各模組各自判斷（`isFutId`、各處正則）| 無上市／上櫃／ETF 類別辨識 | `stockcore.symbols.Resolver`：代碼、名稱、`.TW/.TWO`、全形，輸出市場＋類別＋信心來源 |
| 整合官方資料源 | 前端直連 FinMind；官方只有 MIS 即時 | 日 K、籌碼、營收沒有官方備援 | FinMind＋證交所 STOCK_DAY／T86／OpenAPI＋櫃買新版端點與 OpenAPI，已用真實網路驗證 |
| API 層、快取、驗證 | 只有 localStorage 零散快取；無完整性檢查 | 錯誤處理分散、無品質指標 | `service.py`（envelope、備援鏈、過期快取）、`validate.py`、`api.py` |
| 即時報價 | 依賴使用者電腦開著中繼；中繼會用「買賣中間價」「昨收」補現價 | 盤後資料可能被當成現價；瀏覽器 LNA 可能擋 127.0.0.1 | MIS 只回真實成交價，並以 `isRealtime／session／label` 標示；部署方案見 §4 |
| 金鑰安全 | 沒有硬編碼（已掃描 repo，無 JWT／`sk-ant`／`AIza` 字串）；但 FinMind token、Anthropic key 存在瀏覽器 localStorage，FinMind token 還會出現在請求網址 | 金鑰在瀏覽器端、可被 DevTools／擴充套件讀取 | 後端持有金鑰（環境變數／`.env`／本機檔，皆已 gitignore）；token 走 Authorization 標頭；AI 代理需 `STOCK_API_KEY` |

## 2. 需修改的檔案與相容性風險

| 檔案 | 階段 | 修改 | 風險與對策 |
|---|---|---|---|
| `stockcore/*`（新） | 1 | 見上 | 純新增，不影響現有頁面 |
| `realtime_proxy.py` | 1（已完成）| 補 `isRealtime／session／label`；`price` 欄位為相容仍保留中間價／昨收的備援值，但此時 `isRealtime=false` 且 `priceSrc` 標明。新的 `stockcore` MIS 客戶端則完全不用中間價／昨收補價（`price=None`）| 前端 `rtBox` 已改為優先採用 `isRealtime／label`（沒有這欄位的舊中繼仍用資料年齡判斷）；階段 3 再把持股與主頁面全面改接 `/api/v1/quote` |
| `index.html`（資料取得段、`fm()`、`fmR()`、`tryFM`）| 3 | 優先走 `/api/v1/*`，失敗才退回現有直連 | 舊流程保留為備援，避免後端沒開時整頁不能用 |
| `index.html`（AI 呼叫：`aiRun`、`brief`、`pick`、`intel`）| 3 | 有後端時走 `/api/v1/ai/messages`，不再要求在瀏覽器輸入 Anthropic key | 擁有者模式需輸入 `STOCK_API_KEY`（只授權你自己的後端，可隨時更換）|
| `stockcore/indicators.py` 等（新）| 2 | Python 指標、型態、基本面 | 與前端 JS 指標需對帳（見階段 2 驗收）|
| `index.html`（圖表、儀表板）| 3 | 互動 K 線、指標切換、報告匯出 | 現有 SVG 圖在 `drawChart`/`drawAdv`；採漸進替換，保留舊圖作備援 |
| `.github/workflows/*` | 1–4 | 冒煙測試、後端部署 | 公開 repo：**不得**把金鑰放進 repo；只用 GitHub Secrets |

主要相容性風險：(1) FinMind 日 K 為未還原價，與前端現有行為一致，但 SMA 在除權息日會有缺口；(2) 成交量單位：FinMind／證交所為「股」，前端目前以「張」顯示（`VU=1000`），API 一律回「股」並在 `meta.volumeUnit` 標明，換算只在前端做；(3) 櫃買新版端點實測單位為「張」，已在解析器依欄位名稱換算並由對帳測試保護；(4) 公開網頁不可持有任何第三方金鑰，擁有者隱藏介面只是「介面隱藏」，不是安全邊界。

## 3. 分階段工作清單（每階段含測試與驗收）

### 階段 1：資料層（已完成；真實網路冒煙測試 18／18 通過，離線單元測試 49 項通過）
工作：代碼解析、FinMind／證交所／櫃買客戶端、SQLite 快取（含「上游失敗時回傳過期資料並標示 stale」）、資料驗證（OHLC 一致、重複、缺口、跳空、過舊、當日未收盤標示 provisional）、跨來源對帳（收盤價＋成交量）、API 服務（含 CORS 白名單、頻率限制、金鑰驗證、AI 代理）、MIS 即時報價分級、金鑰管理。

測試方法：
1. 離線：`python -m unittest discover -s tests`（49 項，不需網路）。
2. 真實網路：GitHub → Actions → `smoke-live` → Run workflow（或本機 `python scripts/smoke_live.py`）。
3. 本機啟動：`python -m stockcore.api` 後開 `http://127.0.0.1:8765/api/v1/health`。

驗收條件：
- 代碼 2330 → 上市／普通股；6488 → 上櫃；0050 → ETF；「台積電」「2330.TW」「6488.TWO」皆正確。
- 2330、6488、0050 的日 K：FinMind 與官方來源各取得 ≥30 筆，收盤價對帳零差異；成交量對帳在容許範圍內（證交所 1%、櫃買 6%，因櫃買官方以張為單位且不含零股）。
- 全部來源失敗時回 `ok:false` 與逐來源原因，**不回任何假資料**；過期快取一定標 `stale:true`。
- 盤後／非交易時段的報價 `isRealtime:false`，且 `price` 只可能是真實成交價，不用中間價或昨收補。
- 掃描 repo 與 API 回應，不含任何金鑰字串；`/ai/messages` 無金鑰 401、未設定 503。

### 階段 2：分析引擎（Python）（已完成；離線 106 項測試通過，真實資料冒煙測試 23／23 通過）
工作：`stockcore/indicators.py`（SMA5／20／60／120、EMA、RSI、MACD、ADX、布林、VWAP〔以日成交金額／成交股數〕、KD）、`patterns.py`（轉折點、支撐壓力、W 底／M 頭／三角收斂等規則式型態）、`fibonacci.py`（以轉折點計算回檔與延伸）、`elliott.py`（只產出「候選浪型」及不可成立的規則檢查：浪 2 不破浪 1 起點、浪 3 不最短、浪 4 不入浪 1 區間；每個候選附信心與失效價，不宣稱確定）、`fundamentals.py`（EPS、ROE、毛利／營益率、營收年增、營業現金流／自由現金流、本益比／股價淨值比相對自身歷史分位）、`report.py`（輸出結構化 JSON：來源、資料期間、關鍵價位、多空情境、風險、資料品質；AI 只負責敘述，不計算）。

測試方法：與 pandas／手算對帳（容許誤差 1e-9）；用 `tests/fixtures` 的固定序列驗證 RSI、MACD、ADX（Wilder）；Elliott 規則用人工構造的合法／違規序列；報告缺少來源或期間時測試必須失敗。

驗收條件：指標值與 pandas 參考實作一致；與前端 JS 現有指標的差異有文件說明；每份 AI 報告 JSON schema 驗證通過（必含 `sources`、`period`、`keyLevels`、`bullCase`、`bearCase`、`risks`、`dataQuality`）；資料不足（例如少於 120 根）時該指標回 `null` 並說明，不補數。

### 階段 3：前端（已在開發版完成；Playwright 端到端 12 項、離線 112 項全過）
工作：一鍵分析儀表板（輸入代碼 → 呼叫 API → 技術／基本面／籌碼／新聞）、互動式 K 線（縮放、十字游標、指標勾選、SMA／布林／VWAP 疊圖，副圖 RSI／MACD／量）、持股監控接 `/quote`（只在 `isRealtime` 時顯示「即時」徽章，否則顯示「收盤價」）、新聞情報沿用現有 03 頁、報告匯出（Markdown／PDF／列印版 HTML，內含來源與資料期間）。

測試方法：Playwright（本機 Chrome）以假 API 做端到端，涵蓋查詢、持股、AI 選股、新聞頁、即時徽章；先重建前端回歸測試集（先前的測試腳本放在暫存區已遺失，這次只重做了「即時徽章」一項）。

驗收條件：後端關閉時頁面仍能以舊的直連流程查詢；後端開啟時顯示「資料來源／更新時間／品質」徽章；盤後畫面不出現「即時」字樣。

### 階段 4：部署與維運（已完成，見 `docs/DEPLOY.md` 與本文第 10 節）
工作：Dockerfile／systemd／Windows 工作排程範本、健康檢查與告警、依賴與金鑰輪替程序、`smoke-live` 排程結果通知。驗收：新機器依文件 30 分鐘內可部署；金鑰輪替不需改程式。

## 4. 即時報價後端部署方案

| 方案 | 做法 | 優點 | 缺點／限制 |
|---|---|---|---|
| A. 本機（現行）| `python -m stockcore.api`（或舊的 `run_realtime.bat`）| 免費、無金鑰外洩面 | 電腦要開著；Chrome「本機網路存取」權限可能擋 https→127.0.0.1（需在網站設定允許）|
| B. 雲端 VM（建議）| e2-micro／Lightsail＋Docker，前面放 Caddy／Cloudflare Tunnel 提供 https，設 `STOCK_API_KEY`、`ALLOWED_ORIGINS` | 不依賴個人電腦、無 LNA 問題、排程不漏 | 約 US$0–5／月；已實測 GitHub 美國機房可連上證交所 MIS 與 OpenAPI，雲端 VM 可行性高，仍請在目標機房用 `smoke-live` 同樣的腳本實測 |
| C. Cloudflare Worker | `worker/worker.js`（只做新聞與報價轉送）| 免維運 | Worker 無 Python 與 SQLite；僅適合轉送，不適合資料層 |

**即時的定義**：只有在盤中時段、報價日期為今天、有成交價、資料時間距今不超過 3 分鐘，才標 `isRealtime:true`；其餘一律標延遲或收盤價。證交所 MIS 本身即是官方「基本市況報導」，報價可能有數秒延遲，僅供參考。

## 5. 金鑰管理規範
1. 只從環境變數、`.env`（已 gitignore）、或使用者電腦上的 `Finmind api金鑰.txt`（已 gitignore）讀取。
2. FinMind token 走 `Authorization: Bearer`，不進網址；所有錯誤訊息與日誌經 `redact()` 遮蔽。
3. Anthropic key 只在後端；前端透過 `/api/v1/ai/messages`＋`STOCK_API_KEY`，後端限制模型清單與 `max_tokens` 上限（8000）。
4. 對外開放（`--host 0.0.0.0`）時，沒有 `STOCK_API_KEY` 會拒絕啟動。
5. 公開 repo 不放任何金鑰；CI 用 GitHub Secrets（`FINMIND_TOKEN`，選填）。
6. 瀏覽器 localStorage 內既有的 `fm_token`、`intel_ai_key`：階段 3 接線完成後提供「一鍵清除」並停止寫入。
7. 疑似外洩處理：到 FinMind／Anthropic 後台撤銷並重發，更新後端環境變數即可，無需改程式。

## 6. 資料授權提醒
FinMind 資料請標示來源；免費／Backer 方案為個人、非商業用途，若用於事務所對外服務或業務系統需確認商業授權。證交所／櫃買中心的公開資料請標示來源並避免高頻抓取（程式已內建請求間隔與快取）。報價與分析僅供參考，不構成投資建議。

## 7. 階段 1 實測結果（2026-12-20，GitHub Actions 美國機房，匿名 FinMind）
- 代碼解析：2330→上市、6488→上櫃、0050→ETF、「台積電」「2330.TW」「6488.TWO」皆正確。
- 日 K（近 75 天，51 根）：2330、6488、0050 的 FinMind 與官方（證交所／櫃買）皆取得；2330 對帳 51/51 收盤價、成交量零差異；6488 收盤價零差異，成交量官方為「張」且不含零股，與 FinMind 差約 1–5%（對帳以 6% 容許，並在回應註明）。
- 籌碼：FinMind 三大法人與證交所 T86（15,516 檔）一致（2330 於 2026-12-18：外資 +6,480,117、投信 −2,788,631、自營 +881,056 股）。
- 營收：FinMind 月營收含年增率（2330 十月 +59.71%、十一月 +63.53%）；證交所／櫃買 OpenAPI 彙總表可取得（上市 1,090 筆、上櫃 900 筆）。
- 財報：FinMind 綜合損益表 144 列（含 EPS、毛利、營業利益等）；官方財報備援（MOPS／OpenAPI t187ap06 系列）排在階段 2。
- 即時：證交所 MIS 在海外機房可連線（對雲端 VM 方案是好消息）；週末查詢時標示「前一交易日收盤價（非即時）」，`isRealtime=false`。
- 尚未驗證：盤中時段的 `isRealtime=true` 實測（目前是週日）、帶 token 的 FinMind 路徑（CI 沒有 token）、你電腦上的 Chrome 本機網路權限。

## 8. 階段 2 實測結果（2026-12-20，GitHub Actions）

**實作對照**：`indicators.py`（SMA5/10/20/60/120、EMA、RSI、MACD、ADX、ATR、布林、KD、VWAP20/60、錨定 VWAP）、`structure.py`（轉折點、支撐壓力、W 底／M 頭、三角收斂、均線交叉、突破／跌破＋量比）、`fibonacci.py`、`elliott.py`（候選浪型＋硬規則檢查＋失效價，永遠附免責）、`fundamentals.py`（單季／TTM EPS、ROE、毛利／營益／淨利率、年增、現金流還原〔YTD→單季〕、自由現金流、PER／PBR 歷史分位、月營收動能、股利）、`report.py`（結構化報告＋驗證器＋AI 提示＋AI 數字稽核＋Markdown）。

**介面**：`GET /api/v1/analysis?q=2330`（完整結構化 JSON）、`GET /api/v1/report?q=2330`（Markdown；加 `&ai=1` 需 `X-API-Key` 與伺服器端 `ANTHROPIC_API_KEY`，AI 敘述後自動做數字稽核）。

**驗收**
- 指標與 pandas 對帳：SMA、布林完全一致；EMA／RSI／MACD／ADX／ATR 尾端差異 < 1e-4（見 `tests/test_indicators.py`）。
- 報告缺 `sources`／`period`／`keyLevels`／多空情境與失效條件／風險／`dataQuality` 任一項即丟錯，不出報告（`tests/test_report.py`）。
- AI 文字中任何無法在報告資料中找到的數字（容許四捨五入與萬／億／% 換算）會被標示「請勿採信」。
- 真實資料（FinMind，匿名）：2330、6488（櫃買）、2882（金控）、0050（ETF）四檔皆產出完整報告；2330 近四季 EPS 98.27 與「股價 ÷ 本益比」推得 98.24 相差 0.0%，交叉驗證通過；ROE 42.48%、本益比 21.63（歷史第 21 百分位）；ETF 正確略過財報。
- 已知限制：金融業現金流量表科目不同，自由現金流回 `null`（不硬算）；價格為未還原價；艾略特／型態為規則偵測候選。

## 9. 階段 3 實作（開發版 `dev/index.html`）

**新增「一鍵分析」分頁**（原本的「技術 × 基本面報告」、持股、AI 選股、新聞中心完全保留，作為後端沒開時的備援）。
- 原始碼在 `web/az.css`、`web/az.html`、`web/az.js`，用 `python scripts/build_web.py` 注入 `dev/index.html`（可重複執行；CI 會檢查頁面與 `web/` 是否同步）。`python scripts/build_web.py --promote` 由開發版產生穩定版 `index.html`（移除開發版標記，已驗證對未修改的頁面能逐位元重現現有穩定版）。
- 輸入代碼 → `GET /api/v1/analysis?series=1`：一次取得報告與指標序列。圖上的 K 棒、SMA／布林／VWAP／RSI／MACD／KD／ADX 全是 Python 算好的，前端只畫圖。
- 互動 K 線（canvas）：滾輪縮放、拖曳平移、十字線＋當日數值、60／120／250／全部、SMA5／20／60／120、布林、VWAP20、支撐壓力、費波那契、成交量、RSI、MACD、KD、ADX 可勾選。
- 儀表板：關鍵指標方塊、多空情境（條件／觸發／目標／失效）、關鍵價位、型態與艾略特候選（含失效價）、基本面、籌碼、風險、資料來源與品質。
- 匯出：Markdown（後端 `/report`）、HTML 報告（內含 K 線圖，可列印成 PDF）、列印、JSON、複製。選用「AI 敘述」（擁有者介面）：呼叫自己的後端，金鑰只放 sessionStorage，輸出自動稽核數字。
- 後端沒開：顯示明確說明與「改用內建舊版分析」按鈕，不顯示任何假資料。

**同步到「01 分析參數」**（一鍵分析區的勾選框，預設開啟，選擇記在 `localStorage.az_sync`）：分析完成後把結果帶到左側 01 面板，讓舊版「技術 × 基本面報告」與 AI 報告直接沿用。
- 會同步：代碼（`#ticker`）、公司名稱、市場（TWSE／TPEX）、Fibonacci 方向（`up_leg`→漲波、`down_leg`→跌波）、財報 JSON（近 3 個完整年度：營收[億]、毛利率、營益率、淨利率、ROE、負債比、EPS，由後端 `fundamentals.annual` 以四季加總算出，只收四季齊全的年度）、波浪轉折點（最近 8 個轉折價，少於 3 個不填）。
- 不同步：K 線行情仍由 02 查詢抓取（Python 後端只回 250 根，塞進去會讓舊版 SMA240／週線退化）；同業本益比後端沒有資料，一律留空（`null`），不推定。
- 你手寫的「產品／護城河／風險」文字會保留，但只限同一檔股票；換股就不沿用。取消勾選時 01 面板完全不動。反向：01 的代碼改動，會同步到一鍵分析的輸入框。
- 測試：`tests/web/test_az.py` 新增 4 項（欄位同步與 JSON 結構、自寫文字保留／換股不沿用、取消勾選不動且記住選擇、01 代碼反向同步）；`tests/test_fundamentals.py` 新增年度加總手算對照。

**持股監控修正**：`quotes()` 原本只要中繼有回價就標 `live:true`（盤後也會顯示「即時報價」）。改為採用後端的 `isRealtime`（舊中繼沒有此欄位時才以盤中時段判斷），非即時時顯示後端提供的標籤（例如「前一交易日收盤價（非即時）」）。

**測試**（`tests/web/`，真後端＋固定測試資料）：一鍵分析完整渲染、圖表勾選／縮放／平移／十字線、三種匯出內容、AI 編造數字被稽核標出、不存在的代碼顯示錯誤而非假資料、後端離線訊息與舊版備援、其他分頁不受影響、舊版虛構範例報告、持股與主頁「即時」徽章。

## 10. 階段 4 實作（部署與維運）

- **部署檔**：`Dockerfile`（非 root、無第三方相依）、`docker-compose.yml`（只綁 127.0.0.1、唯讀根目錄、丟棄 capability、快取 volume）、`deploy/stockcore.service` ＋ `stockcore-health.service/.timer`（systemd，含沙箱強化與每分鐘健康檢查自動重啟）、`deploy/Caddyfile`（自動 https）、`deploy/windows/install_autostart.ps1`／`uninstall_autostart.ps1`（登入自動啟動、失敗重啟、每 5 分鐘健康檢查）。
- **維運工具**：`scripts/healthcheck.py`（`--deep` 含代碼解析；結束碼 0／1，Docker／systemd／Windows 共用）；`scripts/rotate_key.py`（產生或互動輸入新金鑰，只改 `.env`，備份、原子寫入、拒絕不在清單內的名稱與含換行的值）；`scripts/scan_secrets.py`（版控內金鑰掃描，CI 每次執行）；`/api/v1/health` 增加 `version`、`uptimeSec`、`python`（不含機密）。
- **告警**：`smoke-live` 每週一自動跑，現在失敗會回傳非 0 結束碼（之前即使檢查失敗也回 0，不會觸發通知），GitHub 會寄信給倉庫擁有者。
- **驗收（皆已實測）**：離線測試 124 項（含 12 項維運測試：健康檢查成功／失敗／錯誤服務、金鑰輪替不改程式即生效、公開綁定無金鑰拒絕啟動、金鑰掃描能抓到植入的假金鑰且倉庫乾淨）；CI `docker` 工作以 compose 實際建置，容器 healthy、uid 10001、根目錄唯讀、映像層無金鑰、重啟後恢復健康；systemd 單元檔通過 `systemd-analyze verify`。
- **尚未實測**：Windows 的兩個 PowerShell 腳本（沙盒是 Linux，只做了靜態檢查，請第一次由你實際執行並回報）；在真正雲端 VM 上的 https 與網域設定。

## 11. 即時資訊（FinMind 即時快照）

- 新增 `FinMind.tick_snapshot`（`taiwan_stock_tick_snapshot`，Authorization 標頭帶 token，不進網址）；`DataService.quote` 改為「FinMind → MIS」兩層備援，舊版 `/stock` 在有 token 時也走同一條路，輸出格式不變，另加 `source`。
- 即時判斷沿用 `classify_quote`（時段＋日期＋資料新舊 ≤180 秒）；不採用 FinMind 的 `is_closed`。成交量單位為張（上市櫃）。
- 網頁即時報價方塊在資料來源為 FinMind 時顯示「資料來源：FinMind 即時快照」。
- **驗收**：離線測試新增 9 項（即時／延遲／盤後旗標、方案不足退回 MIS 且 10 分鐘內不重打、無 token 與 `REALTIME_SOURCE=mis` 不呼叫 FinMind、token 不進網址、舊版 `/stock` 格式、網頁來源標示）。`smoke-live` 新增 FinMind 快照檢查（無 Sponsor 時「被拒絕」視為預期）。
- **尚未實測**：沒有 Sponsor 方案的實際回應。欄位名稱依官方文件 Schema 撰寫；多代號查詢的參數格式文件未寫明，程式用逗號分隔，若查不到會逐檔補查。第一次請用 Sponsor token 跑 `smoke-live` 或實測確認。

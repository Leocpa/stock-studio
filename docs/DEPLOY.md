# STOCK SKILL STUDIO 後端部署與維運手冊

後端（`stockcore`）只用 Python 標準函式庫，沒有第三方相依，三種部署方式擇一。**機密只放伺服器的環境變數／`.env`，不進 repo、不進網頁。**

| 方式 | 適合 | 時間 | 網頁怎麼連 |
|---|---|---|---|
| A. Windows 自己的電腦 | 只有你自己用、電腦白天開著 | 5 分鐘 | 直接用（預設 `http://127.0.0.1:8765`）|
| B. Docker（任何 Linux／雲端 VM） | 想 24 小時運作 | 20–30 分鐘 | `?rt=https://你的網域` |
| C. Linux VM + systemd | 不想裝 Docker | 20–30 分鐘 | 同上 |

## 共通：設定檔（`.env`）
```
cp .env.example .env          # Windows：copy .env.example .env
```
- `STOCK_API_KEY`：對外開放時**必填**（沒有就拒絕啟動）；AI 敘述／AI 代理也靠它授權。用 `python scripts/rotate_key.py --generate STOCK_API_KEY` 產生。
- `FINMIND_TOKEN`：選填；沒有就用匿名額度（約 300 次／小時）。若帳號是 Sponsor 以上方案，個股即時報價會優先用 FinMind 即時快照（見下方「即時報價來源」）。
- `REALTIME_SOURCE`：選填；`auto`（預設，有 token 先試 FinMind，失敗退回證交所 MIS）、`mis`（只用 MIS）、`finmind`（只用 FinMind，不退回）。
- `ANTHROPIC_API_KEY`：選填；只有要用 AI 敘述才需要。
- `ALLOWED_ORIGINS`：允許呼叫的網頁來源，預設含 `https://leocpa.github.io`。

## A. Windows（本機）
1. 解壓縮到 `D:\抓資料程式`，`copy .env.example .env`，把 token 填進 `.env`（或沿用「Finmind api金鑰.txt」）。
2. 雙擊 `run_api.bat` 就能用。要「開機登入後自動啟動、當掉自動重啟、每 5 分鐘健康檢查」：
   `powershell -ExecutionPolicy Bypass -File deploy\windows\install_autostart.ps1`（移除：`uninstall_autostart.ps1`；日誌在 `logs\api.log`）。
3. 驗證：`python scripts\healthcheck.py --deep`。
> 注意：Windows 的兩個 PowerShell 腳本我在沙盒（Linux）裡無法執行，只做了靜態檢查；第一次請你實際跑一遍並回報結果。

## B. Docker（建議的雲端做法）
```
git clone https://github.com/Leocpa/stock-studio && cd stock-studio
cp .env.example .env && python3 scripts/rotate_key.py --generate STOCK_API_KEY
docker compose up -d --build
python3 scripts/healthcheck.py --deep
```
容器以非 root（uid 10001）執行、根目錄唯讀、丟棄所有 capability、只對主機 `127.0.0.1:8765` 開放，快取存在 volume。對外 https：在同一台機器裝 Caddy，套用 `deploy/Caddyfile`（換成你的網域、DNS 指向這台）即自動申請憑證；或改用 Cloudflare Tunnel。CI 的 `docker` 工作每次都用同一份 compose 實際建置並驗證（見 §驗證）。

## C. Linux VM + systemd
```
sudo useradd --system --home /opt/stockcore stockcore
sudo git clone https://github.com/Leocpa/stock-studio /opt/stockcore
sudo install -d -m 750 -o root -g stockcore /etc/stockcore
sudo cp /opt/stockcore/.env.example /etc/stockcore/env && sudo chgrp stockcore /etc/stockcore/env && sudo chmod 640 /etc/stockcore/env   # 填入金鑰
sudo cp /opt/stockcore/deploy/stockcore*.service /opt/stockcore/deploy/stockcore-health.timer /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now stockcore stockcore-health.timer
python3 /opt/stockcore/scripts/healthcheck.py --deep
```
`stockcore-health.timer` 每分鐘檢查，不回應就重啟服務。再裝 Caddy 提供 https（同 B）。

## 讓網頁連到你的後端
- 網址後加一次 `?rt=https://你的網域`（會記在瀏覽器），或用主頁「即時報價」方塊的網址欄。
- 後端在公網時，網頁的 AI 敘述欄位輸入 `STOCK_API_KEY`（只存在該分頁，關閉就清掉）。
- 若網頁是 https、後端是本機 `http://127.0.0.1`，Chrome 會詢問「本機網路存取」，請按允許。

## 金鑰輪替（不需改程式）
1. **自己的 STOCK_API_KEY**：`python scripts/rotate_key.py --generate STOCK_API_KEY` → 重啟服務 → 把新金鑰貼到網頁。
2. **FinMind／Anthropic**：先到官方後台撤銷舊的、發新的，再 `python scripts/rotate_key.py --set FINMIND_TOKEN`（互動輸入，不進命令列歷史；`--env /etc/stockcore/env` 可指定檔案）→ 重啟。
3. 重啟方式：Windows 關掉 `run_api.bat` 視窗再開（或 `Stop/Start-ScheduledTask StockCoreAPI`）；systemd `sudo systemctl restart stockcore`；Docker `docker compose up -d --force-recreate`。
4. 確認新金鑰可用後，刪除 `.env.bak`（內含舊金鑰）。懷疑外洩：先撤銷，再輪替。
5. GitHub Actions 只用 Secrets（`FINMIND_TOKEN`）；CI 的 `scripts/scan_secrets.py` 會擋下任何帶金鑰樣式的提交。

## 監控與告警
- 服務：Docker `HEALTHCHECK`／systemd timer／Windows `StockCoreHealth` 自動重啟；外部監控可打 `GET /api/v1/health`（回傳 `version`、`uptimeSec`，不含任何金鑰）。
- 上游資料源改版：`smoke-live` 每週一 09:17（台北）自動跑真實資料測試，**失敗時結束碼非 0 → GitHub 寄信通知倉庫擁有者**（也可到 Actions 手動執行）。
- 資料品質：每份報告的 `dataQuality` 與 `sources` 會標示失敗或過期快取的資料集。

## 備份與維護
- 唯一的狀態是快取（SQLite），遺失只會讓下一次查詢變慢，不需備份。機密請自行備份到密碼管理員。
- 升級：`git pull && docker compose up -d --build`（systemd：`git pull && sudo systemctl restart stockcore`）。沒有第三方套件，不會有相依更新問題；升級後跑 `python -m unittest discover -s tests`。
- 資料授權：FinMind 免費／Backer 方案為個人非商業用途，事務所對外提供服務需確認商業授權；證交所／櫃買資料請標示來源並避免高頻請求（程式已內建間隔與快取）。

## 驗證（每次推送自動執行）
- `tests` 工作流程：離線單元測試、金鑰掃描、前端頁面同步檢查、systemd 單元檔語法；`docker` 工作：用同一份 `docker-compose.yml` 建置、等待 `healthy`、確認非 root／唯讀根目錄／映像層無金鑰、重啟後恢復健康。
- 本機：`python -m unittest discover -s tests`；前端端到端 `python -m pytest tests/web`（需要 Playwright 與 Chrome）。

## 疑難排解
| 現象 | 原因／處理 |
|---|---|
| 啟動時「拒絕啟動：…STOCK_API_KEY」 | 綁定非本機位址卻沒設金鑰；設定 `.env` 後重啟 |
| 網頁 403 `origin` | 網頁網址不在 `ALLOWED_ORIGINS`；加入後重啟 |
| 網頁 429 | 每個 IP 每分鐘 120 次上限；稍候或調整 |
| FinMind 402／limit | 匿名額度用完；設定 `FINMIND_TOKEN`，或等下一小時（有過期快取時會標 `stale`）|
| 報告某資料集顯示「失敗」 | 看 `sources[].error`；官方備援只涵蓋日 K 與籌碼，財報目前只有 FinMind |


## 即時報價來源

- 順序：FinMind `taiwan_stock_tick_snapshot`（需 Sponsor 以上，Sponsor 約每 10 秒更新、Sponsor Pro 每秒）→ 證交所 MIS。沒設 token、方案不足（400／401／403）、額度用盡、格式不符或查無資料，都會自動退回 MIS；失敗後 10 分鐘內不再重試 FinMind，避免白白消耗額度。回應的 `meta.notes` 會寫明退回原因，每筆報價有 `source`。
- 「是否即時」只看成交時間：必須在盤中時段、成交日為今天、且距現在不超過 180 秒；盤後、收盤價、前一交易日資料一律標非即時。FinMind 的 `is_closed` 欄位不納入判斷。
- 網頁的主頁即時報價方塊與持股監控走舊版 `/stock`：後端有 FinMind token 時改由同一個服務回覆（格式不變），沒有 token 就維持原本的 MIS 流程。
- FinMind 官方提醒：個股即時需於會員中心填姓名、電話、地址，期限 2027-01-31，逾期未填會回 403（本系統會自動退回 MIS，但就不是 FinMind 來源了）；2027-02-01 起每次最多 50 檔（本系統一次最多 30 檔）。
- 期貨、選擇權快照（`taiwan_futures_snapshot`、`taiwan_options_snapshot`，約 30 秒更新）目前未接入，期貨維持原本的期交所即時報價。

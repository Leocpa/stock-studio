# V2 排程（Windows 工作排程器，只註冊目前使用者的工作，不需要系統管理員）。
# 用法：powershell -ExecutionPolicy Bypass -File deploy\windows\install_v2_tasks.ps1 [-WhatIf] [-Force]
#   -WhatIf  只列出會建立的工作，不實際註冊
#   -Force   即使偵測到「不是本腳本建立、但也會執行 stockcore.v2.cli」的工作也繼續
# 工作名稱一律 StockV2_ 開頭；重複執行本腳本只會「覆蓋同名工作」，不會產生重複排程。
# 時間皆為這台電腦的本機時間，請確認電腦時區為台北。假日由程式依交易日曆略過，不需要在排程器排除。
# Telegram 預設 Dry Run（只記錄不送出）。要實際發送，請自行在「使用者環境變數」設定
#   TELEGRAM_MODE=live、TELEGRAM_BOT_TOKEN、TELEGRAM_CHAT_ID；本腳本不處理任何金鑰。
param([switch]$WhatIf, [switch]$Force)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$py = (Get-Command python -ErrorAction Stop).Source
if (-not (Test-Path (Join-Path $root 'stockcore\v2\cli.py'))) { throw "找不到 stockcore\v2\cli.py，請在專案資料夾內執行。" }
New-Item -ItemType Directory -Force -Path (Join-Path $root 'logs') | Out-Null

# 偵測重複：別的名稱、卻也在跑 V2 工作的排程
$mine = @('Premarket','Scan','Cards','Monitor','UpdatePrices','Report','Chips') | ForEach-Object { "StockV2_$_" }
$others = Get-ScheduledTask | Where-Object {
  $_.TaskName -notin $mine -and ($_.Actions | Where-Object { "$($_.Arguments)" -like '*stockcore.v2.cli*' })
}
if ($others -and -not $Force) {
  Write-Host "發現可能重複的排程：" ($others.TaskName -join ', ')
  throw "請先確認或刪除上述工作，或加 -Force 忽略。"
}

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$days = 'Monday','Tuesday','Wednesday','Thursday','Friday'
$keep = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -MultipleInstances IgnoreNew
$nolate = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -ExecutionTimeLimit (New-TimeSpan -Minutes 8) -MultipleInstances IgnoreNew   # 盤中輪詢：錯過就算了，不補跑

function Add-V2Task($name, $job, $triggers, $settings, $desc) {
  $cmd = "/c cd /d `"$root`" && `"$py`" -m stockcore.v2.cli job $job >> logs\v2.log 2>&1"
  $act = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument $cmd -WorkingDirectory $root
  if ($WhatIf) { Write-Host "[WhatIf] $name -> job $job"; return }
  Register-ScheduledTask -TaskName $name -Action $act -Trigger $triggers -Settings $settings -Principal $principal -Description $desc -Force | Out-Null
  Write-Host "已註冊 $name"
}
function At($hhmm) { New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $hhmm }

Add-V2Task 'StockV2_Premarket'    'premarket'     (At '07:00') $keep '盤前檢查（交易日）'
Add-V2Task 'StockV2_Scan'         'scan'          (At '08:00') $keep '日 K 掃描與評分'
Add-V2Task 'StockV2_Cards'        'cards'         (At '08:20') $keep '3 主攻＋3 備選卡片'
# 盤中：09:00 觀察期一次，09:15 起每 10 分鐘到 13:25；階段（進場／僅風控／收盤檢查）由程式依時間判斷
$obs = At '09:00'
$rep = At '09:15'
$r = New-ScheduledTaskTrigger -Once -At '09:15' -RepetitionInterval (New-TimeSpan -Minutes 10) -RepetitionDuration (New-TimeSpan -Hours 4 -Minutes 15)
$rep.Repetition = $r.Repetition
Add-V2Task 'StockV2_Monitor'      'tick'          @($obs, $rep) $nolate '盤中監控（每 10 分鐘）'
Add-V2Task 'StockV2_UpdatePrices' 'update_prices' (At '18:00') $keep '更新日 K'
Add-V2Task 'StockV2_Report'       'report'        (At '20:00') $keep '盤後報告'
Add-V2Task 'StockV2_Chips'        'chips'         (At '22:00') $keep '更新法人籌碼'

if (-not $WhatIf) {
  Write-Host "完成。檢查：python -m stockcore.v2.cli status    日誌：$root\logs\v2.log"
  Write-Host "第一次請先手動執行：python -m stockcore.v2.cli migrate；再 job update_prices、chips、scan。"
}

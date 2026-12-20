# 讓 StockCore API 在 Windows 登入後自動啟動，當掉會自動重啟；另有每 5 分鐘一次的健康檢查，不回應就重啟。
# 用法（在專案資料夾按右鍵「以 PowerShell 執行」，或）：
#   powershell -ExecutionPolicy Bypass -File deploy\windows\install_autostart.ps1
# 移除：uninstall_autostart.ps1。不需要系統管理員權限（只註冊目前使用者的工作）。
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$py = (Get-Command python -ErrorAction Stop).Source
if (-not (Test-Path (Join-Path $root 'stockcore\api.py'))) { throw "找不到 stockcore\api.py，請在專案資料夾內執行。" }

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
  -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

# 服務本體：用 pythonw 以免跳出黑視窗；日誌寫到 logs\api.log
New-Item -ItemType Directory -Force -Path (Join-Path $root 'logs') | Out-Null
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }
$cmd = "/c cd /d `"$root`" && `"$pyw`" -m stockcore.api >> logs\api.log 2>&1"
$a1 = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument $cmd -WorkingDirectory $root
Register-ScheduledTask -TaskName 'StockCoreAPI' -Action $a1 -Trigger (New-ScheduledTaskTrigger -AtLogOn -User $user) `
  -Settings $settings -Principal $principal -Description 'StockCore API（127.0.0.1:8765）' -Force | Out-Null

# 健康檢查：不健康就重啟服務工作
$hc = Join-Path $root 'scripts\healthcheck.py'
$arg = "-NoProfile -WindowStyle Hidden -Command `"& '$py' '$hc' --url http://127.0.0.1:8765; if (`$LASTEXITCODE -ne 0) { Stop-ScheduledTask -TaskName StockCoreAPI; Start-Sleep 3; Start-ScheduledTask -TaskName StockCoreAPI }`""
$a2 = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg -WorkingDirectory $root
$t2 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName 'StockCoreHealth' -Action $a2 -Trigger $t2 -Settings $settings -Principal $principal `
  -Description 'StockCore 健康檢查' -Force | Out-Null

Start-ScheduledTask -TaskName 'StockCoreAPI'
Write-Host "已安裝：StockCoreAPI（登入自動啟動）與 StockCoreHealth（每 5 分鐘檢查）。"
Write-Host "驗證：python scripts\healthcheck.py --deep    日誌：$root\logs\api.log"

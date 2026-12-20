# 移除 V2 的所有排程工作（只動名稱以 StockV2_ 開頭者）。資料庫與日誌不會被刪除。
$ErrorActionPreference = 'Stop'
Get-ScheduledTask -TaskName 'StockV2_*' -ErrorAction SilentlyContinue | ForEach-Object {
  Unregister-ScheduledTask -TaskName $_.TaskName -Confirm:$false
  Write-Host "已移除 $($_.TaskName)"
}

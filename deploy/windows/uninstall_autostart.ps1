# 移除自動啟動與健康檢查工作（不會刪任何資料或金鑰）。
foreach ($n in 'StockCoreHealth', 'StockCoreAPI') {
  Stop-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue
}
Write-Host "已移除。"

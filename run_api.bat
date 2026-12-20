@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 啟動 StockCore API（只開放本機 127.0.0.1:8765）。關閉這個視窗即停止。
echo FinMind token 會自動讀取同資料夾的 .env 或 "Finmind api金鑰.txt"（不會上傳）。
python -m stockcore.api
pause

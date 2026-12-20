@echo off
cd /d "%~dp0"
echo Starting Sanvi Collection Inventory Management...
start "" http://127.0.0.1:3000
python app.py
pause

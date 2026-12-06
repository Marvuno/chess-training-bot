@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Virtual env not found. Run setup first - see README.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m chess_trainer.ui
pause

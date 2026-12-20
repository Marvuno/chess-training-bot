@echo off
cd /d "%~dp0.."
echo Extend the opening book deeper along chosen openings (needs internet + your Lichess token in .env).
echo Examples:  Scotch Game: Scotch Gambit      or several:  Ruy Lopez; Caro-Kann Defense
echo.
".venv\Scripts\python.exe" -m chess_trainer.openings.deepen %*
pause

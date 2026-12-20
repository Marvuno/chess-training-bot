@echo off
rem Optional: installs Maia-3 (human-like engine) into engines\maia3-env\, separate from the bot's .venv.
rem Maia-3 is a separate project (https://github.com/CSSLab/maia3, AGPL-3.0) - nothing from it is in this repo.
cd /d "%~dp0.."
if not exist "engines" mkdir engines
cd engines
setlocal

if not exist "maia3-src\pyproject.toml" (
  where git >nul 2>nul
  if errorlevel 1 (
    echo Git not found. Download the ZIP from https://github.com/CSSLab/maia3 ,
    echo unzip it into the engines folder and rename it to maia3-src, then run this again.
    pause
    exit /b 1
  )
  echo Downloading Maia-3's code into maia3-src ...
  git clone https://github.com/CSSLab/maia3.git maia3-src || goto :fail
)

if not exist "maia3-env\Scripts\python.exe" (
  echo Creating maia3-env ...
  py -3.12 -m venv maia3-env 2>nul || py -3.11 -m venv maia3-env 2>nul || py -3.10 -m venv maia3-env 2>nul || py -3 -m venv maia3-env || goto :fail
)

echo Installing Maia-3 and PyTorch (large download, a few minutes) ...
"maia3-env\Scripts\python.exe" -m pip install --upgrade pip || goto :fail
"maia3-env\Scripts\python.exe" -m pip install .\maia3-src || goto :fail

set MODEL=%MAIA_MODEL%
if "%MODEL%"=="" set MODEL=23m
echo Downloading the Maia-3 %MODEL% model ...
"maia3-env\Scripts\python.exe" -m maia3.cache --model maia3-%MODEL% || goto :fail

echo.
echo Maia-3 is installed. Restart LAUNCH.bat - the Play page will show Maia-3.
pause
exit /b 0

:fail
echo.
echo Something went wrong above. Copy the error and ask for help (see README, Optional: Maia-3).
pause
exit /b 1

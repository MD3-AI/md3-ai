@echo off
rem Capture method benchmark (Windows, dev only). Run start_recorder.bat once first (it creates the venv).
rem Start a game (Practice Tool), run this, go back to the game and keep moving for about 2-3 minutes.
rem Nothing is saved except the result file. Keep this file ASCII + CRLF.
chcp 65001 >nul
set PYTHONUTF8=1
set VPY=%LOCALAPPDATA%\ChronosCoach\venv-py312\Scripts\python.exe
if not exist "%VPY%" (
  echo Run start_recorder.bat first.
  pause
  exit /b 1
)
"%VPY%" "%~dp0bench_capture.py" --seconds 15 --wait 10 --out "%LOCALAPPDATA%\ChronosCoach\bench_last.json" %*
pause

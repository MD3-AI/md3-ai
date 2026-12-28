@echo off
rem Chronos Label Studio launcher (Windows, for teammates). Double-click to run.
rem Settings check only: start_labelstudio.bat --check
rem Keep this file ASCII + CRLF: cmd.exe misreads UTF-8 Korean text in .bat files.
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_labelstudio.ps1" %*
if errorlevel 1 pause

@echo off
rem Chronos Coach app launcher (Windows). Double-click to run.
rem Keep this file ASCII + CRLF: cmd.exe misreads UTF-8 Korean text in .bat files.
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_app.ps1"
if errorlevel 1 pause

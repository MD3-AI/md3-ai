@echo off
rem Chronos recorder launcher (Windows). Double-click to run. Example: start_recorder.bat --demo
rem Keep this file ASCII + CRLF: cmd.exe misreads UTF-8 Korean text in .bat files.
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_recorder.ps1" %*
if errorlevel 1 pause

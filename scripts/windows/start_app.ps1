# Chronos Coach 사용자 앱 실행기 (Windows, 개발 전용)
#   1) 녹화 관제를 창 없이 켠다 (Python·FFmpeg 준비도 그 실행기가 한다). 이미 켜져 있으면 그대로 둔다.
#   2) 사용자 앱을 창 없이 켜고 브라우저로 연다: http://127.0.0.1:8790/app
# 끌 때는 앱의 '프로그램 끄기'. 로그는 %LOCALAPPDATA%\ChronosCoach\app.log
# 이 파일은 UTF-8(BOM) 으로 저장해야 Windows PowerShell 5.1 에서 한글이 안 깨진다.

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).ProviderPath
$Home2 = Join-Path $env:LOCALAPPDATA 'ChronosCoach'

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'start_recorder.ps1') --no-browser
if ($LASTEXITCODE -ne 0) { exit 1 }

$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = Join-Path $Repo 'src'
if ($Repo.StartsWith('\\')) {
    # 저장소가 WSL 안에 있으면 영상은 관제와 같은 곳에, DB 는 Windows 폴더에 둔다 (네트워크 경로의 SQLite 는 잠금 오류가 난다)
    if (-not $env:ARTIFACT_ROOT) { $env:ARTIFACT_ROOT = Join-Path $env:SystemDrive 'ChronosData' }
    if (-not $env:DATABASE_URL) { $env:DATABASE_URL = 'sqlite:///' + (Join-Path $Home2 'app.db').Replace('\', '/') }
}
$Script = Join-Path $Repo 'scripts\run_app.py'
Start-Process -FilePath (Join-Path $Home2 'venv-py312\Scripts\pythonw.exe') -ArgumentList "`"$Script`"" -WindowStyle Hidden
Write-Host '[chronos] Chronos Coach 를 켰습니다. 잠시 뒤 브라우저가 열립니다.' -ForegroundColor Cyan
Start-Sleep 2
exit 0

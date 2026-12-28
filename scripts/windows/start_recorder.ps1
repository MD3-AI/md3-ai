# Chronos 녹화 관제 실행기 (Windows, 개발 전용)
#
# git pull 후 start_recorder.bat 더블클릭이면 끝나도록 필요한 것을 알아서 준비한다.
#   1) Python 3.12 찾기 (없으면 winget 으로 설치할지 묻는다)
#   2) 가상환경 만들기: %LOCALAPPDATA%\ChronosCoach\venv-py312 (저장소 밖, 개인 경로 고정 없음)
#   3) pyproject.toml 의 의존성 설치 (바뀌었을 때만 다시 설치)
#   4) FFmpeg 찾기 (없으면 winget 으로 설치할지 묻는다)
#   5) scripts\record_web.py 를 창 없이(pythonw) 실행 → 브라우저가 열리고 이 창은 닫힌다
#      끌 때는 관제 화면의 '관제 종료' 버튼. 검은 창으로 보려면 --foreground
#
# 저장 위치: 환경변수 ARTIFACT_ROOT 가 있으면 그것, 없으면 저장소의 artifacts\ (Git 제외 폴더).
#   저장소가 WSL 안(\\wsl...)에 있으면 영상 쓰기가 느려지므로 %SystemDrive%\ChronosData 를 쓴다.
# 이 파일은 UTF-8(BOM) 으로 저장해야 Windows PowerShell 5.1 에서 한글이 안 깨진다.

param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)

# VS Code 에디터 위 ▷ 버튼(PowerShell 확장)으로 실행하면 확장의 디버거 안에서 돌아서,
# 확장이 끊기면(connect ETIMEDOUT 등) 녹화기도 같이 꺼진다.
# 그래서 확장 안에서 실행된 경우 별도 창으로 다시 띄우고 여기서는 바로 끝낸다.
if ($Host.Name -eq 'Visual Studio Code Host') {
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"")
    if ($Rest) { $argList += $Rest }  # 옵션이 없으면 $Rest 는 null 이라 그냥 더하면 오류가 난다
    Start-Process powershell.exe -ArgumentList $argList -ErrorAction Stop
    Write-Host '[chronos] 녹화기를 별도 창으로 띄웠습니다. 끌 때는 그 창을 X 로 닫으면 됩니다.' -ForegroundColor Cyan
    return
}

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$Repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).ProviderPath
$Home2 = Join-Path $env:LOCALAPPDATA 'ChronosCoach'
$Venv = Join-Path $Home2 'venv-py312'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'

function Say($msg) { Write-Host "[chronos] $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "[chronos] $msg" -ForegroundColor Red; exit 1 }

function Ask-Install($what, $id) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "$what 이(가) 없고 winget 도 없습니다. $what 을(를) 직접 설치한 뒤 다시 실행하세요."
    }
    $a = Read-Host "[chronos] $what 이(가) 없습니다. winget 으로 설치할까요? [Y/n]"
    if ($a -and $a -notmatch '^[Yy]') { Fail "$what 없이 진행할 수 없습니다." }
    winget install -e --id $id --silent --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { Fail "$what 설치 실패 (winget 코드 $LASTEXITCODE)" }
}

function Find-Python312 {
    # py 런처 → 사용자 설치 기본 위치 → 전체 사용자 설치 위치 순서
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $p = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() }
    }
    foreach ($c in @(
            (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
            (Join-Path $env:ProgramFiles 'Python312\python.exe'))) {
        if (Test-Path $c) { return $c }
    }
    return $null
}

# 1) Python 3.12
$Py = Find-Python312
if (-not $Py) {
    Ask-Install 'Python 3.12' 'Python.Python.3.12'
    $Py = Find-Python312
    if (-not $Py) { Fail 'Python 3.12 설치 후에도 찾지 못했습니다. 새 창에서 다시 실행해 보세요.' }
}
Say "Python: $Py"

# 2) 가상환경
if (-not (Test-Path $VenvPy)) {
    Say "가상환경 만드는 중: $Venv"
    New-Item -ItemType Directory -Force -Path $Home2 | Out-Null
    & $Py -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail '가상환경 생성 실패' }
}

# 3) 의존성 (pyproject.toml 이 바뀌었을 때만)
$Pyproject = Join-Path $Repo 'pyproject.toml'
$Stamp = Join-Path $Venv 'chronos-deps.sha256'
$Hash = (Get-FileHash $Pyproject -Algorithm SHA256).Hash
if (-not (Test-Path $Stamp) -or (Get-Content $Stamp -Raw).Trim() -ne $Hash) {
    Say '의존성 설치 중 (처음 한 번은 몇 분 걸립니다)...'
    $Req = Join-Path $Home2 'requirements.txt'
    & $VenvPy -c "import sys,tomllib; d=tomllib.load(open(sys.argv[1],'rb'))['project']['dependencies']; open(sys.argv[2],'w',encoding='utf-8').write('\n'.join(d))" $Pyproject $Req
    if ($LASTEXITCODE -ne 0) { Fail 'pyproject.toml 읽기 실패' }
    & $VenvPy -m pip install --disable-pip-version-check -q -r $Req
    if ($LASTEXITCODE -ne 0) { Fail '의존성 설치 실패 (인터넷 연결 확인)' }
    Set-Content -Path $Stamp -Value $Hash
}

# 4) FFmpeg (데모는 필요 없음)
$Demo = $Rest -contains '--demo'
if (-not $Demo) {
    $ff = & $VenvPy -c "import sys; sys.path.insert(0, sys.argv[1]); from chronos.recording.ffmpeg_capture import find_ffmpeg; print(find_ffmpeg() or '')" (Join-Path $Repo 'src')
    if (-not $ff) {
        Ask-Install 'FFmpeg' 'Gyan.FFmpeg'
        $ff = & $VenvPy -c "import sys; sys.path.insert(0, sys.argv[1]); from chronos.recording.ffmpeg_capture import find_ffmpeg; print(find_ffmpeg() or '')" (Join-Path $Repo 'src')
        if (-not $ff) { Fail 'FFmpeg 설치 후에도 찾지 못했습니다. 새 창에서 다시 실행해 보세요.' }
    }
    $env:CHRONOS_FFMPEG = $ff.Trim()
    Say "FFmpeg: $env:CHRONOS_FFMPEG"
}

# 5) 저장 위치와 실행
if (-not $env:ARTIFACT_ROOT -and $Repo.StartsWith('\\')) {
    $env:ARTIFACT_ROOT = Join-Path $env:SystemDrive 'ChronosData'
}
if ($env:ARTIFACT_ROOT) { Say "저장 위치: $env:ARTIFACT_ROOT\recordings" }
$env:PYTHONPATH = Join-Path $Repo 'src'
$Script = Join-Path $Repo 'scripts\record_web.py'
# 기본: 창 없이(pythonw) 백그라운드로 띄우고 이 창은 닫는다. 끌 때는 관제 화면의 '관제 종료' 버튼.
# 검은 창에서 직접 보고 싶으면: start_recorder.bat --foreground
$Foreground = $Rest -contains '--foreground'
# 빈 인자(배치 파일의 %* 가 비었을 때 생김)는 버린다
$PassArgs = @($Rest | Where-Object { $_ -and $_ -ne '--foreground' })
if ($Foreground) {
    & $VenvPy $Script @PassArgs
    exit $LASTEXITCODE
}
$VenvPyw = Join-Path $Venv 'Scripts\pythonw.exe'
if (-not (Test-Path $VenvPyw)) { Fail "pythonw.exe 가 없습니다: $VenvPyw" }
$ArgList = @("`"$Script`"", '--background') + ($PassArgs | ForEach-Object { "`"$_`"" })
Start-Process -FilePath $VenvPyw -ArgumentList $ArgList -WindowStyle Hidden
Say '녹화 관제를 백그라운드로 켰습니다. 잠시 뒤 브라우저에 관제 화면이 열립니다.'
Say ("끄기: 관제 화면 오른쪽 위 '관제 종료' 버튼 · 로그: " + (Join-Path $Home2 'recorder.log'))
Start-Sleep 3
exit 0

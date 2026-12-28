# Chronos 라벨 스튜디오 실행기 (Windows, 개발 전용, 팀원용)
#
# git pull 후 start_labelstudio.bat 더블클릭이면 체력바 라벨링 화면이 열린다.
#   1) Python 3.12 찾기 (없으면 winget 으로 설치할지 묻는다)
#   2) 라벨 스튜디오 전용 가상환경: %LOCALAPPDATA%\ChronosCoach\venv-labelstudio
#      (의존성이 많아 앱 환경 venv-py312 와 섞지 않는다)
#   3) label-studio 설치 (정해 둔 버전이 아닐 때만)
#   4) 그림 폴더 연결: 저장소의 data\ (Git 제외 폴더) 를 LOCAL_FILES_DOCUMENT_ROOT 로 켠다
#   5) http://localhost:8080 으로 실행 (이미 켜져 있으면 화면만 연다). 끌 때는 이 창을 닫는다.
#
# 라벨 스튜디오의 계정·작업·라벨은 %LOCALAPPDATA%\ChronosCoach\labelstudio 에만 저장된다
# (저장소 밖, 원드라이브 밖). 계정·토큰·그림·라벨은 커밋하거나 공유하지 않는다.
# 설정만 보려면: start_labelstudio.bat --check   브라우저 없이: --no-browser
# 이 파일은 UTF-8(BOM) 으로 저장해야 Windows PowerShell 5.1 에서 한글이 안 깨진다.

param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

$LsVersion = '1.23.2'   # A 의 PC 와 같은 버전 (docs/vision/LABELING_TOOL_DECISION.md)
$Port = 8080
# WSL 안의 저장소(\\wsl...)에서도 ..\.. 가 남지 않도록 전체 경로로 정리한다
$Repo = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$Home2 = Join-Path $env:LOCALAPPDATA 'ChronosCoach'
$Venv = Join-Path $Home2 'venv-labelstudio'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$Check = $Rest -contains '--check'
# 그 밖의 옵션은 label-studio start 에 그대로 넘긴다 (예: --no-browser). 빈 인자는 버린다
$PassArgs = @($Rest | Where-Object { $_ -and $_ -ne '--check' })

function Say($msg) { Write-Host "[chronos] $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "[chronos] $msg" -ForegroundColor Red; exit 1 }

function Find-Python312 {
    # py 런처 → 사용자 설치 기본 위치 → 전체 사용자 설치 위치 순서
    if (Get-Command py -ErrorAction SilentlyContinue) {
        # 3.12 가 없으면 py 가 오류를 출력한다. 'Stop' 이면 여기서 멈추므로 이 함수 안에서만 푼다
        $ErrorActionPreference = 'Continue'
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

# 그림 폴더: 이미 정해 둔 값이 있으면 그것, 없으면 저장소의 data\
# (make_hp_bar_label_tasks.py 가 data\processed\label_candidates\hp_bars\<세션>\ 에 그림을 둔다)
$DocRoot = if ($env:LOCAL_FILES_DOCUMENT_ROOT) { $env:LOCAL_FILES_DOCUMENT_ROOT } else { Join-Path $Repo 'data' }
$DataDir = if ($env:LABEL_STUDIO_BASE_DATA_DIR) { $env:LABEL_STUDIO_BASE_DATA_DIR } else { Join-Path $Home2 'labelstudio' }
$Config = Join-Path $Repo 'docs\vision\labelstudio_hp_bars.xml'
$Guide = Join-Path $Repo 'docs\vision\HP_BAR_LABELING_GUIDE.md'

# 이미 켜져 있으면 새로 켜지 않고 화면만 연다
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy -and -not $Check) {
    Say "라벨 스튜디오가 이미 켜져 있습니다. 화면만 엽니다: http://localhost:$Port"
    Start-Process "http://localhost:$Port"
    exit 0
}

# 1) Python 3.12
$Py = Find-Python312
if (-not $Py) {
    if ($Check) { Fail 'Python 3.12 없음' }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { Fail 'Python 3.12 을 직접 설치한 뒤 다시 실행하세요.' }
    $a = Read-Host '[chronos] Python 3.12 이 없습니다. winget 으로 설치할까요? [Y/n]'
    if ($a -and $a -notmatch '^[Yy]') { Fail 'Python 3.12 없이 진행할 수 없습니다.' }
    winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
    $Py = Find-Python312
    if (-not $Py) { Fail 'Python 3.12 설치 후에도 찾지 못했습니다. 새 창에서 다시 실행해 보세요.' }
}

if ($Check) {
    Say "Python: $Py"
    Say "가상환경: $Venv (있음: $(Test-Path $VenvPy))"
    Say "라벨 스튜디오 버전: $LsVersion"
    Say "그림 폴더(LOCAL_FILES_DOCUMENT_ROOT): $DocRoot (있음: $(Test-Path $DocRoot))"
    Say "저장 위치(LABEL_STUDIO_BASE_DATA_DIR): $DataDir"
    Say "라벨 설정 파일: $Config (있음: $(Test-Path $Config))"
    Say "포트 $Port 사용 중: $([bool]$busy)"
    exit 0
}

# 2) 가상환경
if (-not (Test-Path $VenvPy)) {
    Say "라벨 스튜디오 전용 가상환경 만드는 중: $Venv"
    New-Item -ItemType Directory -Force -Path $Home2 | Out-Null
    & $Py -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail '가상환경 생성 실패' }
}

# 3) label-studio 와 고정한 의존성 (버전 목록이 바뀌었을 때만 설치)
$Pins = Join-Path $PSScriptRoot 'labelstudio-constraints.txt'
$Stamp = Join-Path $Venv 'chronos-labelstudio.sha256'
$Hash = (Get-FileHash $Pins -Algorithm SHA256).Hash + " $LsVersion"
if (-not (Test-Path $Stamp) -or (Get-Content $Stamp -Raw).Trim() -ne $Hash) {
    Say "label-studio $LsVersion 설치 중 (처음 한 번은 몇 분 걸립니다)..."
    $env:PYTHONPATH = $null
    & $VenvPy -m pip install --disable-pip-version-check -q "label-studio==$LsVersion" -c $Pins
    if ($LASTEXITCODE -ne 0) { Fail 'label-studio 설치 실패 (인터넷 연결 확인)' }
    Set-Content -Path $Stamp -Value $Hash
}

# Windows 보안(스마트 앱 컨트롤 등)이 DLL 을 막으면 알아보기 어려운 오류가 나므로 먼저 확인해 알려 준다
& $VenvPy -c 'import psycopg'
if ($LASTEXITCODE -ne 0) { Fail '필요한 모듈(psycopg)을 불러오지 못했습니다. 위 오류에 "애플리케이션 제어 정책"이 있으면 이 PC 의 Windows 보안이 막은 것입니다. 이 경우 WSL 에서 라벨 스튜디오를 켜세요.' }

# 4) 그림 폴더 연결과 저장 위치
New-Item -ItemType Directory -Force -Path $DocRoot, $DataDir | Out-Null
$env:LOCAL_FILES_SERVING_ENABLED = 'true'
$env:LOCAL_FILES_DOCUMENT_ROOT = $DocRoot
$env:LABEL_STUDIO_BASE_DATA_DIR = $DataDir
$env:COLLECT_ANALYTICS = 'false'   # 사용 통계 보내지 않음

# 5) 실행
Say "라벨 스튜디오를 켭니다: http://localhost:$Port (끌 때는 이 창을 닫으세요)"
Say '처음이면: 로컬 계정 만들기 → 새 프로젝트 → Labeling Setup 의 Code 에 아래 설정 붙여넣기'
Say "  라벨 설정: $Config"
Say "  라벨 기준: $Guide"
Say '  작업 가져오기: scripts\make_hp_bar_label_tasks.py 로 만든 tasks.json 을 Import'
Say '  단축키: 1 나 / 2 팀 / 3 상대 / 4 모름 → 체력 줄 가운데를 한 번 클릭'
# label-studio.exe 를 거치면 인자가 밀려 'invalid choice' 로 꺼지는 것을 확인해서 파이썬으로 직접 켠다.
# 기본값(0.0.0.0)은 같은 공유기의 다른 기기에도 열리므로 이 PC 에서만 접속되게 한다
# 오류 내용을 외부(sentry.io)로 보내는 기본 설정도 끈다. PowerShell 5.1 은 빈 환경변수를 못 만들어서 파이썬 안에서 비운다
# (켜 두면 새로 설치되는 sentry-sdk 3.x 와 맞지 않아 시작도 못 한다)
$Boot = 'import os; os.environ.update(SENTRY_DSN=str(), FRONTEND_SENTRY_DSN=str()); from label_studio.server import main; main()'
& $VenvPy -c $Boot start --port $Port --internal-host 127.0.0.1 @PassArgs
if ($LASTEXITCODE -ne 0) { Fail "라벨 스튜디오가 오류로 꺼졌습니다 (코드 $LASTEXITCODE)" }

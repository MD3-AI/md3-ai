# Chronos Coach

[날짜별 공동 작업 내역](CHANGELOG.md) · [푸시 전 작성 양식](CHANGELOG.md#template)

**멀티모달 시계열 기반 의사결정 분석 AI** — 종료된 LoL 경기에서 누가, 언제, 어디서, 무엇을, 왜 다르게 했으면 더 좋은 결과를 기대할 수 있었는지 근거와 한계를 분석하는 2인 개발 프로젝트.

## 하이라이트에서 바로 복기하기

Windows에서 빌드한 **ChronosCoach.exe**를 실행하면 브라우저가 열린다. 팀 서버 주소와 Riot 키가 없어도 영상 복기가 가능하다. 실행 파일은 로컬 빌드 결과물이며 Git에는 포함하지 않는다. 소스로 실행할 때는 프로젝트 환경에서 `python replay_desktop.py`를 사용한다.

1. 기본 문서 폴더의 `League of Legends/Highlights`에서 MP4와 WebM을 최신순으로 표시한다. 제목을 누르면 바로 재생된다. 저장 위치를 바꿨다면 **다른 폴더 선택**을 누른다. **새로고침**은 기본 폴더를 다시 읽는다.
2. **교전 장면 추가** 또는 **저체력 장면 추가**를 누르면 현재 재생 위치를 기록한다. 체력 바가 없는 관전 영상도 가능하다. 같은 유형을 5초 이내에 다시 표시하면 기존 카드를 연다. **장면 시작에서 정지**로 해당 시각을 확인한 뒤 **이어서 재생**하거나 질문으로 돌아갈 수 있다. 이때 당시 플레이어에게 보이지 않았던 정보는 답변에 사용하지 않는다.
3. 장면의 상황과 조건을 차례로 선택하면 두 가지 행동과 각각의 부담을 확인할 수 있다. 기억이 불분명하면 **확인 불가**를 선택한다. 조건이 확인되지 않으면 과제를 요청하지 않는다.
4. **AI 연습 과제 받기**를 누르면 로컬 모델이 조건에 맞는 후보를 두 순서로 검토한다. 선택이 다르면 두 과제를 비교하도록 표시한다. **과제 선정 근거**에서 사용한 답변과 모델 처리 기록을 볼 수 있다. 모델이 없거나 검증에 실패하면 기본 과제임을 표시한다.
5. 다음 경기 목표를 입력하고 **복기 기록 저장 (.txt)**을 누른다. 직접 표시와 자동 감지 목록의 기록은 따로 저장한다. 영상을 바꾸거나 창을 닫으면 화면의 기록은 초기화된다.

영상 파일과 목표 메모는 모델에 전달하지 않는다. 이 기능은 영상의 픽셀을 모델이 해석하는 방식이 아니다. 장면 시각과 사용자가 답한 상황·조건을 바탕으로 과제를 고른다. 상세 설정은 [로컬 코치 사용 및 검증](docs/LOCAL_COACH.md)을 참고한다.

## 녹화 영상으로 먼저 복기하기

프로젝트 환경에서 `python run.py server`를 실행해 [첫 화면](http://127.0.0.1:8000/)을 연다. 영상 분석에는 Riot 키가 필요 없다. 기존 Riot ID 검색은 하단에서 펼칠 수 있다.

1. 본인 시점 MP4 또는 WebM을 선택하거나 끌어 놓는다. 영상은 브라우저 안에서 읽으며 서버로 전송하지 않는다.
2. 초록색 체력 바가 보일 때 일시 정지한다. 하단 확대 화면에서 숫자를 피해 체력 바 전체 폭을 빈 부분까지 드래그한다. 현재 추정 체력이 실제와 비슷한지 확인한다.
3. **전체 영상 분석**을 누른다. 결과 카드에서 시작 5초 전부터 재생해 당시 교전과 귀환 판단을 검토한다.

2초마다 초록색 막대 길이를 추정한다. 4초 이내 35%p 이상 감소하거나 30% 이하가 10초 이상 지속되면 복기 후보로 표시한다. 급락은 8초 이내 중복 표시를 줄인다. 막대가 사라진 시점은 측정에서 제외한다. 화면 하단 중앙에 고정된 체력 바가 필요하다. 색상 변경이나 편집, 화면 가림으로 오차가 생길 수 있다. 이 규칙은 사망이나 판단 실수를 확정하지 않는다.

## 웹에서 경기 복기하기

설치 후 `chronos312`에서 `python run.py server` 또는 메뉴 3번을 실행하고 [전적 검색](http://127.0.0.1:8000/)을 연다. 예제 계정 **연습생#KR1**을 선택한 다음 원하는 경기를 클릭한다. 첫 번째 예제는 기존 합성 분석을 실행하고 실행 이력을 저장한다. 다른 두 예제는 타임라인 복기를 보여준다. 예제 승패와 KDA는 화면 확인용 합성 값이다.

실제 조회는 기본적으로 꺼져 있다. [사용 범위](docs/policies/DATA_AND_POLICY_CHECKLIST.md)를 확인하고 이용 승인을 받은 뒤 로컬 `.env`에 `RIOT_API_ENABLED=true`와 `RIOT_API_KEY`를 설정한다. [Riot 공식 문서](https://developer.riotgames.com/docs/lol)에 따라 게임 이름과 태그로 계정을 찾는다. 비밀번호는 필요 없다.

현재 한국 서버 랭크 목록을 5건씩 요청한다. 선택한 경기의 내 사망·교전 처치 또는 도움·주요 몬스터 처치 참여 시점을 최대 5개까지 복기한다. 같은 유형의 첫 사건에서 5초 이내인 기록은 한 묶음으로 표시하고 영상은 첫 사건 15초 전부터 재생한다. 실제 계정 경로는 모의 응답으로만 검증했다. 실제 경기에서 시야와 위치를 자동으로 판단하는 기능과 코칭 영상 출력은 후속 단계다. 실제 전적은 로컬 DB에 저장하지 않는다.

## 전적에서 전체 경기 열기

개발 PC에서는 `python run.py server --riot`를 실행하고 키를 입력한다. 전적 검색 후 **▶**가 붙은 경기를 한 번 누르면 해당 경기 ID의 녹화본은 웹에서 무음으로 시작하고, 녹화본이 없으면 같은 패치의 리플레이를 LoL에서 열도록 요청한다. 경기별 복기는 별도로 표시한다.

- [Riot 리플레이 안내](https://support.riotgames.com/en-us/league-of-legends/gameplay/replays-faq-pro-tips/)에 따라 아직 없는 리플레이는 LoL 대전 기록에서 다운로드한 후 다시 검색한다. 공개 Match API는 경기 전체 영상을 전송하지 않는다. 패치가 달라진 리플레이는 실행하지 않는다.
- Windows 문서 폴더의 `League of Legends/Replays/KR-123.rofl` 또는 `KR_123.rofl`을 찾는다. Riot 설치 정보에서 정식 서버 게임 경로를 읽고, 기본 설치 위치도 확인한다. 서명과 주·부 버전을 검사한다. 사용자 지정 리플레이 폴더는 지원하지 않는다. 직접 실행 방식은 클라이언트 버전에 따라 실패할 수 있다. 이 경우 LoL 대전 기록에서 재생한다.
- **내 PC 영상 선택**은 별도 MP4 또는 WebM을 열기 위한 선택 기능이다. 파일은 브라우저에서만 재생된다. 파일명이나 녹화 완료 상태만으로 영상이 경기 전체를 포함하는지 검증할 수는 없다.

### 다른 Windows 사용자에게 배포하기

1. 운영자는 Riot 사용 승인을 확인한 후 서버 환경에만 `RIOT_API_ENABLED=true`와 `RIOT_API_KEY`를 설정한다. `python -m uvicorn chronos.api.shared:app --host 127.0.0.1 --port 8100`으로 전적 전용 API를 띄운다. 공개 전 HTTPS 프록시와 접근 제어, 요청 제한을 설정한다. 개발용 전체 API 서버를 공개하지 않는다.
2. 배포 폴더에 `ChronosCoach.exe`와 `chronos-server.txt`를 함께 둔다. 텍스트 파일은 운영 중인 HTTPS 서버 기본 주소 한 줄만 담는다. API 키나 .env는 포함하지 않는다. 주소 파일이 없으면 영상 복기 전용으로 시작한다. 같은 PC 개발 테스트용으로만 `http://127.0.0.1:8100`도 허용한다.
3. 사용자는 LoL이 설치된 PC에서 실행 파일을 열고 자동으로 뜨는 브라우저에서 전적을 검색한다. 서버에 Riot ID와 검색·복기 요청만 전달한다. 영상 조회와 게임 실행은 사용자 PC에서 처리한다. 실행기 창을 닫으면 연결이 끝난다.
4. 소스 실행은 프로젝트 환경에서 `python replay_desktop.py https://팀서버주소`를 사용한다. Windows 빌드에는 별도 Python 환경에서 `pip install pyinstaller fastapi uvicorn pydantic` 후 아래 명령을 사용한다. PyInstaller가 서버와 화면을 묶어 사용자가 Python을 설치할 필요가 없다. Conda 기반이면 빌드 시 해당 환경의 Library\bin이 PATH에 있어야 한다.

```powershell
python -m PyInstaller --onefile --paths src --specpath build --add-data "$PWD\frontend\index.html;frontend" --name ChronosCoach replay_desktop.py
.\dist\ChronosCoach.exe --check
```

### 녹화본 자동 연결

- 자동 연결하려면 경기 영상 제목 옆 ID가 `KR_123`일 때 프로젝트의 `artifacts/videos/KR_123.mp4`로 둔다. 이 폴더는 필요할 때 직접 만든다. `ARTIFACT_ROOT` 환경변수를 지정한 경우 그 위치를 기준으로 한다.
- 지정 파일이 없으면 `artifacts/recordings/rec_*/session.json`에서 `status=completed`, `game.match_id`가 같은 세션의 `video.mp4`를 찾는다. 녹화 중인 파일은 사용하지 않는다.
- 카드의 **영상 보기**로 장면 시각에 이동한다. 영상 시차는 영상 시각에서 경기 시각을 뺀 초 단위 값이다. 녹화를 30초 일찍 시작했다면 30, 30초 늦게 시작했다면 -30을 입력한다. 정지·배속·편집된 영상에서는 오차가 발생할 수 있다.
- 녹화본은 로컬에서만 사용한다. 직접 선택한 영상에는 자동 분석을 적용하지 않는다.

## 담당자별 진행 상황

[이종수 작업순서](docs/WORK_PLAN_B.md) · [오동경 작업순서](docs/WORK_PLAN_A.md)

[개발 가이드](docs/DEVELOPMENT_GUIDE.md)에서 공통 스키마, DB 관계도, API 6개, 분석 기준과 Git 규칙을 확인한다. [확장 계획](docs/FUTURE_PLAN.md)은 MVP 이후 검토한다.

**1주차 목표**는 합성 경기 한 건을 읽고 장면별 판단과 근거를 리포트로 저장한 뒤, 같은 입력으로 같은 결과가 나오는지 확인하는 것이다.

2026-12-21 기준으로 저장소에서 구현과 테스트를 확인한 항목에 체크했다. 이름은 [4주 실행 계획](docs/MVP_PLAN.md)의 담당 범위를 나타낸다.

### 오동경(A) · 영상 분석과 판단 규칙

- [x] [합성 미니맵](src/chronos/vision/synthetic.py)에서 관심 영역을 자르고 아이콘 탐지와 좌표 변환을 테스트한다.
- [x] [장면 특징](src/chronos/features/scene_features.py)에서 관측 인원 0명과 관측값 누락을 구분한다.
- [x] [판단 규칙](src/chronos/analysis/rule_baseline.py)으로 수적 열세 장면에서 대안 두 개를 제시하고 근거가 부족하면 판단을 보류한다.
- [x] [실제 미니맵 고리 탐지와 점 평가](docs/vision/experiments/2026-12-21_minimap_ring_v1.md)를 한 경기에서 실험했다.
- [ ] **다음 작업**으로 과대 집계 4장의 원인을 분류하고 새 영상에서 라벨링 시간과 추적 오류를 측정한다.
- [ ] 2~4주차에 거리 특징을 추가하고 탐지 실패 사례, 동기화 오차, 처리 시간을 기록한다.

### 이종수(B) · 데이터 수집과 저장, API와 화면

- [x] [공통 스키마 초안](src/chronos/schemas/contracts.py)과 [근거 검증](src/chronos/schemas/validation.py)을 구현하고 잘못된 입력을 거부하는지 테스트한다.
- [x] [환경 설치 파일](setup_env.py)을 구성하고 Windows PC 한 대에서 의존성 검사와 단위 테스트를 통과했다.
- [x] [합성 경기](tests/fixtures/fixture_001_match.json)를 읽어 SQLite에 저장하고 같은 경기를 다시 넣어도 중복되지 않는지 확인한다.
- [x] FastAPI 상태 확인 경로를 만들고 장면별 판단과 근거 ID를 고정 형식 리포트로 저장한다.
- [x] 웹에서 데모 Riot ID를 검색하고 합성 경기 목록을 표시한다.
- [ ] **다음 작업**으로 로컬 리플레이와 경기 ID·패치를 대조하고 재생 가능 여부를 검증한다.
- [ ] 2~3주차에 시각 동기화, 경기 선택 시 자동 분석, 근거 조회, LLM 검증을 연결한다.
- [ ] 4주차에 React 화면에서 분석 상태, 오류, 판단 근거를 확인할 수 있게 한다.

### 공동 작업

- [x] [합성 경기·비전 관측값·기대 결과](tests/fixtures/)를 준비하고 [장면별 테스트](tests/unit/test_features_and_analysis.py)로 판단과 보류 사례를 확인한다.
- [ ] **먼저** 같은 커밋에서 두 사람 모두 아래 설치 작업을 실행하고 Python·패키지 버전과 테스트 결과를 비교한다.
- [ ] 스키마 필수값, 누락 표현, 시야 범위와 허용·금지 근거 ID를 상호 검토한다.
- [x] 합성 경기 입력부터 리포트 저장까지 두 번 실행해 결과가 같고 중복 저장이 없는지 확인한다.
- [ ] 실제 자료 사용 전에 API와 영상의 수집·학습·공유 허용 범위를 확인하고 기록한다.
- [ ] 4주차에 두 PC에서 데모를 재현하고 [설계서](docs/CHRONOS_COACH_DESIGN.md)의 M01~M10 측정 결과와 미검증 항목을 정리한다.

## 개발 환경 설정

팀 공통 Conda 환경 이름은 `chronos312`다. 아래는 [setup_env.py](setup_env.py)에 지정하고 Windows 11에서 검증한 버전이다.

| 구성 요소 | 버전 | 용도 |
| --- | --- | --- |
| Python | `3.12.10` | 프로젝트 실행 |
| SQLAlchemy | `2.0.59` | SQLite 저장 및 트랜잭션 |
| FastAPI / Uvicorn | `0.168.3` / `0.58.0` | 로컬 API |
| python-dotenv | `1.2.4` | 환경변수 |
| HTTPX2 / Ruff | `2.18.1` / `0.17.8` | API 테스트 및 코드 검사 |
| Pydantic | `2.14.4` | 공통 데이터 검증 및 JSON 변환 |
| numpy | `2.5.5` | 영상 배열과 수치 연산 |
| opencv-python-headless | `4.14.0.94` | 영상 프레임 처리와 미니맵 분석 |
| PyYAML | `6.0.5` | YAML 설정 파일 읽기 |
| pytest | `9.2.0` | 자동 테스트 실행 |

### VS Code에서 한 번에 설치하기

1. 로컬 AI 코칭을 쓰려면 [Ollama](https://ollama.com/download)를 먼저 설치하고 실행한다. Conda와 Python 3가 설치된 PC에서 인터넷에 연결하고 [setup_env.py](setup_env.py)를 연다.
2. VS Code Python 확장의 **▶ Run Python File**을 누른다.
3. 터미널에 `SUCCESS`가 표시되면 `Python: Select Interpreter`에서 `chronos312`를 선택한다.

파일 하나만 복사해도 환경 생성과 패키지 설치, 의존성 검사가 가능하다. 저장소 루트에서 실행하면 프로젝트도 설치하고 테스트를 실행한다. 기존 환경은 Python 버전이 일치할 때만 재사용하며 패키지를 지정 버전으로 맞춘다.

저장소에서 실행하면 환경 설치 후 로컬 Ollama에서 `qwen3:8b`를 확인한다. 없는 경우에만 약 5.2 GB를 내려받는다. 이 모델은 텍스트 기반 연습 과제 선택에 사용한다. 모델 가중치는 Git 저장소에 포함하지 않는다. Ollama가 없거나 다운로드가 실패해도 기본 환경과 규칙 기반 복기는 사용할 수 있다.

- 기존 환경에서 모델만 설치하거나 다시 확인하려면 `python setup_env.py --model-only`를 실행한다.
- 모델 없이 환경만 설치하려면 `python setup_env.py --skip-model`을 실행한다.

### 다른 PC에서 실행할 때

저장소 전체를 원하는 위치에 내려받고 `setup_env.py`를 실행한다. 경로를 직접 수정할 필요는 없다. 저장소를 옮겼다면 설치 파일을 다시 실행해 새 위치를 등록한다. 기본 실행에는 `.env`가 필요 없다. `DATABASE_URL`과 `ARTIFACT_ROOT`의 상대 경로는 저장소 루트를 기준으로 해석한다. 개인별 절대 경로는 로컬 `.env`에만 둔다.

## 개발 메뉴

최초 설치 후 VS Code에서 `chronos312`를 선택하고 [run.py](run.py)를 열어 ▶ 버튼을 누른다. 처음에는 **1번 환경 점검 → 9번 임시 분석** 순서로 각각 실행한다. 메뉴는 한 번에 한 작업을 실행하고 종료한다.

| 번호 | 터미널 명령 | 동작 |
| --- | --- | --- |
| 1 | `python run.py doctor` | Python·패키지 버전, 설정, 합성 입력과 기존 SQLite DB 점검 |
| 2 | `python run.py demo` | 합성 경기 등록과 분석. 실행할 때마다 새 분석 이력 저장 |
| 3 | `python run.py server` | 로컬 API 시작. Ctrl+C로 종료 |
| 4 | `python run.py status` | 테이블별 저장 건수 조회 |
| 5 | `python run.py init` | 없는 테이블 생성. 기존 데이터 유지 |
| 6 | `python run.py import` | 합성 경기만 등록. 같은 원본은 재사용 |
| 7 | `python run.py test` | 전체 테스트 실행 |
| 8 | `python run.py lint` | 백엔드와 실행 도구 Ruff 검사 |
| 9 | `python run.py trial` | 새 임시 DB에서 합성 분석 후 임시 DB 폐기 |
| 10 | `python run.py grade` | 조언 채점 화면(`/grading`) 열기. Ctrl+C로 종료 |

### 백엔드 설정과 분석 로그

[backend.yaml](configs/backend.yaml)에서 `python run.py server`의 주소·포트와 SQLite 경로, 로그 폴더를 관리한다. DB와 로그 폴더는 환경변수 → 로컬 `.env` → YAML 순으로 적용한다. 키는 `DATABASE_URL`, `LOG_DIR`이다.

API와 `demo`는 `logs/analysis-YYYY-MM-DD.log`에 UTC 날짜 기준으로 실행 ID, 종료 상태, 마지막 단계, 전체 소요 시간(ms), 예외 유형을 한 줄씩 기록한다. 원본 데이터와 예외 메시지는 기록하지 않는다. `trial`은 실행 로그를 남기지 않는다.

## 한국어 코칭 에이전트

`python run.py trial` 또는 메뉴 9번으로 합성 경기의 코칭 카드 3개를 확인한다. 20분 강가 장면에서는 아군 합류 대기와 후퇴의 조건, 기대 효과, 부담, 근거 ID와 신뢰도를 비교한다. 적 인원을 확인할 수 없는 장면과 영상이 없는 장면은 각각 보류 이유를 보여준다.

[코칭 에이전트](src/chronos/agents/coach.py)는 기존 규칙이 만든 후보를 검증해 한국어 문장으로 구성한다. 외부 모델 호출 없이 동작한다. 인용 근거가 잘못되면 저장을 중단하고 인원 수를 대조할 수 없으면 코칭을 보류한다. 경기 종료 후의 결과는 판단 카드에 표시하지 않는다.

`demo` 또는 API로 새 분석을 실행하면 `GET /analyses/{run_id}` 응답의 `coaching` 배열에서 장면별 카드를 조회할 수 있다. 기존 분석 이력에는 이 필드가 없다. 시간은 경기 기준이며 영상 정지·합성은 후속 작업이다.

## 게임 녹화 관제 실행하기 (Windows, 개발 전용)

`git pull` 후 `scripts\windows\start_recorder.bat`을 더블클릭하면 된다.

- Python 3.12·FFmpeg 가 없으면 winget 으로 설치할지 묻는다. 가상환경과 의존성은 알아서 준비한다(저장소 밖 `%LOCALAPPDATA%\ChronosCoach`).
- 브라우저에 녹화 관제가 열린다. 본인 게임이 시작되면 자동으로 녹화하고 끝나면 멈춘다(관전·리플레이 제외).
- **하이라이트:** 녹화 세션을 눌러 연 창에서 내 챔피언을 확인하고 **하이라이트 만들기**를 누른다. 결과는 `highlight_clips` 폴더에 저장된다. 다른 플레이어 닉네임이 보이므로 공유하지 않는다.
- 인코더는 이 PC 에서 되는 것 중 게임 부담이 가장 적은 것(NVIDIA → CPU → Intel)을 자동으로 고른다.
- 녹화 파일은 `artifacts\recordings\`(Git 제외)에 저장된다. 다른 플레이어 정보가 들어 있으니 공유·커밋하지 않는다.
- 게임이 아닌 창(동영상 등)은 '영상 창 녹화' 카드에서 창을 골라 찍는다. 소리는 없고, `artifacts\window_recordings\`에 게임 녹화와 따로 저장된다. 남의 영상은 권리 확인 없이 학습·공유하지 않는다.
- 화면만 미리 보려면 `start_recorder.bat --demo`(가짜 게임). WSL 터미널에서는 `scripts/windows/start_recorder.sh --demo`. 자세한 내용은 [녹화 방식 비교](docs/recording/CAPTURE_OPTIONS.md).

## 합성 경기 한 건 실행하기

설치 후 저장소 루트에서 아래 명령을 실행한다.

```bash
conda activate chronos312
python -m uvicorn chronos.api.main:app --host 127.0.0.1 --port 8000
```

사용자 화면 틀은 같은 서버의 `http://127.0.0.1:8000/app`에서 연다. 첫 화면, 로그인(화면만), 검색·영상 넣기, 경기 목록, 분석 순서다. 기존 화면은 `/`에 그대로 있다.

1. [로컬 API 문서](http://127.0.0.1:8000/docs)에서 **Try it out**을 선택한다. `GET /health`로 서버와 DB를 확인한다.
2. `POST /matches`에 `{"match_id":"fixture_001"}`을 보내고 응답의 경기 UUID를 복사한다.
3. `POST /matches/{match_id}/analyses`에 경기 UUID를 넣어 실행한다. 반환된 `run_id`로 `GET /analyses/{run_id}`를 조회한다.
4. 영상이 없는 장면이 포함돼 `partial`이 정상이다. 세 장면 중 첫 장면에 대안 2개가 나오고 나머지는 판단을 보류한다. 재분석 이력은 경기 상세 조회에서 확인한다.

기본 DB는 `data/chronos.db`다. 테스트만 하려면 `python -m pytest tests -q`를 실행한다. 통합 테스트는 임시 DB를 사용한다.

참고: 쉘에 `PYTHONPATH`가 설정돼 있으면(다른 프로젝트 경로 등) 테스트 결과가 다른 PC와 달라질 수 있다. 이 프로젝트 터미널에서는 `unset PYTHONPATH` 후 실행한다.

## 설계 문서

- [리포트 검수 진단과 사용법](docs/HITL_REVIEW.md), [HITL 확장 설계서(제안)](docs/CHRONOS_COACH_HITL_DESIGN.md). P0~P1만 구현했고 P2~P5는 시작하지 않았다.
- [첫날 공동 작업과 4주 실행 계획](docs/MVP_PLAN.md)에서 오동경(A)과 이종수(B)의 담당 범위, 버전과 모델 선정 근거를 확인한다.

- [AGENTS.md](AGENTS.md): 코딩 에이전트용 개발 규칙, 구현 순서와 금지 범위.
- [전체 개발 설계서](docs/CHRONOS_COACH_DESIGN.md): 목표, 아키텍처, 모듈 계약, DB/API, 4주 MVP, 평가, 역할 분담, 후속 계획 및 정책 위험.

정책 및 AI 학습·상업화 권한을 확인하기 전에는 실제 데이터를 이용한 상업 서비스로 제공하지 않는다. 실시간 게임 보조는 개발하지 않는다.

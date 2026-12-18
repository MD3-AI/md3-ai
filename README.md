# Chronos Coach

**멀티모달 시계열 기반 의사결정 분석 AI** — 종료된 LoL 경기에서 누가, 언제, 어디서, 무엇을, 왜 다르게 했으면 더 좋은 결과를 기대할 수 있었는지 근거와 한계를 분석하는 2인 개발 프로젝트.

## 이 폴더의 상태

이 압축 패키지는 **개발 시작용 설계 문서**다. 아직 프로그램, 서버, 학습 모델 또는 실제 데이터 수집 코드가 들어 있지 않다. 첫 달에는 종료된 경기 분석 흐름을 end-to-end로 완성하고, 이후 모델과 에이전트를 개선한다.

## VS Code에서 시작

1. 압축을 풀고 VS Code에서 `chronos-coach` 폴더를 연다.
2. `docs/CHRONOS_COACH_DESIGN.md`를 읽고 팀원 A/B 역할과 공통 데이터 계약을 확인한다.
3. 팀 GitHub 저장소를 연결한다. 이미 존재하는 저장소라면 두 문서와 AGENTS.md를 적절히 추가하고 기존 파일을 덮어쓰지 않는다.
4. VS Code의 코딩 에이전트에 아래 요청을 붙여 넣어 첫 작업부터 시작한다.

> AGENTS.md와 docs/CHRONOS_COACH_DESIGN.md를 모두 읽어줘. 현재 저장소를 확인하고 4주 MVP 중 1주차의 공통 개발 환경과 공통 스키마를 먼저 설계하고 구현해줘. 초기에는 Riot API 키, 외부 계정, 실제 학습 데이터 없이 실행되는 직접 작성한 합성 fixture 기반 파이프라인을 구축해. A/B 담당 영역을 지키고 이번 단계의 파일, 실행 방법, 테스트 결과, 다음 작업을 보고해줘. 이후 기능은 한꺼번에 구현하지 말고 이슈 단위로 진행해줘.

## 개발 환경 설정

기준은 Python 3.11 환경 `chronos311`이다(설계서 15장).

```bash
conda create -n chronos311 python=3.11
conda activate chronos311
python -m pip install -e ".[dev]"
python -m pytest tests/unit -q
```

### ROS 등 다른 Python 경로가 쉘에 잡혀 있는 경우

`~/.bashrc`에서 ROS(`source /opt/ros/<distro>/setup.bash`)를 불러오면 `PYTHONPATH`에 ROS 패키지 경로가 붙는다. 그러면 pytest가 ROS의 플러그인(`ament-*`, `launch-testing` 등)을 자동으로 불러오고, ROS 경로의 패키지가 프로젝트 의존성보다 먼저 import될 수 있다. 결과가 다른 팀원 PC나 CI와 달라지므로 **이 프로젝트 작업 쉘에서만** ROS 경로를 끈다. conda/venv를 활성화해도 `PYTHONPATH`는 그대로 남으므로 직접 해제해야 한다.

```bash
# 이 프로젝트용 터미널에서만 실행 (.bashrc는 수정하지 않는다)
unset PYTHONPATH
conda activate chronos311
python -m pytest tests/unit -q
```

확인 방법: `echo $PYTHONPATH`가 비어 있어야 하고, pytest 출력의 `plugins:` 줄에 `ament`, `launch-testing`이 없어야 한다. 쉘을 그대로 두고 한 번만 확인하려면 `env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest tests/unit -q`를 쓴다.

## 설계 문서

- [첫날 공동 작업과 4주 실행 계획](docs/MVP_PLAN.md)에서 오동경(A)과 이종수(B)의 담당 범위, 버전과 모델 선정 근거를 확인한다.

- [AGENTS.md](AGENTS.md): 코딩 에이전트용 개발 규칙, 구현 순서와 금지 범위.
- [전체 개발 설계서](docs/CHRONOS_COACH_DESIGN.md): 목표, 아키텍처, 모듈 계약, DB/API, 4주 MVP, 평가, 역할 분담, 후속 계획 및 정책 위험.

## 개발 상태

- [ ] 공통 저장소/가상환경/스키마
- [ ] fixture 기반 end-to-end baseline
- [ ] 공식 API/영상 입력 방식 및 이용 권한 확인
- [ ] 동기화 및 장면 자동 선정
- [ ] 비전 특징 추출 및 멀티모달 결합
- [ ] 근거 기반 AI 리포트/검증
- [ ] 로컬 UI 및 통합 테스트
- [ ] MVP 측정/문서/데모

정책 및 AI 학습·상업화 권한을 확인하기 전에는 실제 데이터를 이용한 상업 서비스로 제공하지 않는다. 실시간 게임 보조는 개발하지 않는다.

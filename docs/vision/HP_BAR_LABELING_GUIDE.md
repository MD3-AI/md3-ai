# 화면 체력바 라벨링 기준 (초안)

- 상태: **초안** · 작성: ODK2(A) · 2026-12-23
- 설정 파일: [labelstudio_hp_bars.xml](labelstudio_hp_bars.xml) · 계획: [YOLO 계획](YOLO_MICRO_PLAN.md)
- 그림 출처: `scripts/extract_fight_frames.py` 로 뽑은 **본인 시점 녹화** 한타 프레임만 (관전자 영상 금지)

## 작업 만들기

1. 한타 프레임 뽑기: `python scripts/extract_fight_frames.py <세션 폴더>`
2. 작업 파일: `python scripts/make_hp_bar_label_tasks.py <artifact_root>/vision/fight_frames/<세션> --target 300`
   - 같은 간격으로 고른 그림을 `data/processed/label_candidates/hp_bars/<세션>/` (Git 제외)에 복사하고, 본인 시점 규칙 v1 박스를 **초안(predictions)** 으로 채운다. 초안은 정답이 아니다.
3. Label Studio 를 `LOCAL_FILES_DOCUMENT_ROOT=<저장소>/data` 로 켜고 `tasks.json` 을 가져온다 (각자 로컬 스크립트, 계정·토큰은 Git 에 넣지 않음).
4. 작업을 열면 초안 박스가 보인다. 틀린 것은 지우고, 빠진 것은 그리고, 라벨이 틀리면 바꾼 뒤 제출한다.

## 클래스

| 라벨 | 뜻 | 화면에서 구분 |
|---|---|---|
| `self_hp_bar` | 녹화한 사람 본인 챔피언 | 기본 설정에서 초록/노랑 계열, 내 챔피언 위 |
| `ally_hp_bar` | 같은 팀 챔피언 | 파랑 계열 |
| `enemy_hp_bar` | 상대 팀 챔피언 | 빨강 계열 |
| `unknown_hp_bar` | 체력바는 맞지만 진영을 못 가림 | 색이 이펙트로 가려짐 등 |

- 색 설정(색약 모드 등)이 다를 수 있다. 색이 아니라 **누구인지**로 라벨한다 (본인은 화면 가운데 근처 + 입력과 같이 움직임).
- 미니언·몬스터·포탑·와드 체력바는 라벨하지 않는다 (챔피언만).

## 박스 그리는 법

- 체력바 **틀 전체**: 왼쪽 레벨 상자부터 오른쪽 끝까지, 위아래로 체력·자원 줄을 모두 포함한다.
- 닉네임 줄은 박스에 넣지 않는다. 닉네임을 읽거나 적지 않는다.
- 화면 끝에서 잘린 체력바는 보이는 부분만 박스, 메모에 `hard_case`.
- 겹친 체력바는 각각 따로 박스 (가려진 쪽도 짐작되는 범위로), 메모에 `overlap`.

## 나누기

- 학습·검증·평가는 **세션(경기) 단위**로 나눈다 (`manifest.json` 의 `session_id`). 같은 경기 프레임이 섞이면 성능이 부풀려진다.
- 0.5초 간격 프레임은 서로 비슷하다. 라벨 우선순위는 교전마다 처치 직전(`phase=before_first_kill` 마지막 3초)부터.

## 보관

- 프레임·라벨·내보낸 파일은 `<artifact_root>/vision/` 아래 로컬에만 둔다. 커밋·공유하지 않는다.

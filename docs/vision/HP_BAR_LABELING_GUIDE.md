# 화면 체력바 라벨링 기준 (초안)

- 상태: **초안** · 작성: ODK2(A) · 2026-12-23
- 설정 파일: [labelstudio_hp_bars.xml](labelstudio_hp_bars.xml) · 계획: [YOLO 계획](YOLO_MICRO_PLAN.md)
- 그림 출처: `scripts/extract_fight_frames.py` 로 뽑은 **본인 시점 녹화** 한타 프레임만 (관전자 영상 금지)

## 작업 만들기

1. 한타 프레임 뽑기: `python scripts/extract_fight_frames.py <세션 폴더>`
2. 작업 파일: `python scripts/make_hp_bar_label_tasks.py <artifact_root>/vision/fight_frames/<세션> --target 300`
   - 같은 간격으로 고른 그림을 `data/processed/label_candidates/hp_bars/<세션>/` (Git 제외)에 복사하고, 본인 시점 규칙 v1 결과를 **초안(predictions)** 으로 채운다. 초안은 정답이 아니다.
   - 기본 초안은 체력 줄 가운데 점(`--shape point`, 한 번 클릭 방식). 예전 박스 초안은 `--shape box`.
3. Label Studio 를 `LOCAL_FILES_DOCUMENT_ROOT=<저장소>/data` 로 켜고 `tasks.json` 을 가져온다 (계정·토큰은 Git 에 넣지 않음).
   - Windows: `scripts/windows/start_labelstudio.bat` 더블클릭 (설치부터 켜기까지, 설정만 보기는 `--check`). Windows 보안(애플리케이션 제어 정책)이 `psycopg` 를 막는 PC 에서는 켜지지 않으므로 WSL 에서 켠다.
4. 작업을 열면 초안 점이 보인다. 틀린 것은 지우고, 빠진 것은 찍고, 라벨이 틀리면 바꾼 뒤 제출한다.

## 클래스

| 라벨 | 뜻 | 화면에서 구분 |
|---|---|---|
| `self_hp_bar` | 녹화한 사람 본인 챔피언 | 기본 설정에서 초록/노랑 계열, 내 챔피언 위 |
| `ally_hp_bar` | 같은 팀 챔피언 | 파랑 계열 |
| `enemy_hp_bar` | 상대 팀 챔피언 | 빨강 계열 |
| `unknown_hp_bar` | 체력바는 맞지만 진영을 못 가림 | 색이 이펙트로 가려짐 등 |

- 색 설정(색약 모드 등)이 다를 수 있다. 색이 아니라 **누구인지**로 라벨한다 (본인은 화면 가운데 근처 + 입력과 같이 움직임).
- 미니언·몬스터·포탑·와드 체력바는 라벨하지 않는다 (챔피언만).

## 찍는 법 (한 번 클릭, 2026-12-24부터)

- 단축키 `1` 나 · `2` 팀(아군) · `3` 상대(적) · `4` 모름 을 누르고 **체력 줄의 가로·세로 가운데**를 한 번 클릭한다.
- 라벨 바꾸기: 찍힌 점을 클릭해 고른 뒤 숫자 단축키를 누른다. 지우기: 점을 고르고 `Backspace`.
- 작업 목록 위 **Label All Tasks** 버튼으로 시작하면 제출(`Ctrl+Enter`) 뒤 다음 미완료 작업이 자동으로 열린다 (프로젝트 순서: Sequential sampling). 목록에서 한 장씩 열면 자동으로 넘어가지 않는다.
- 점은 내보낼 때 `chronos.vision.hp_bar_shapes.box_from_point` 로 아래 "박스 범위"와 같은 고정 크기 박스가 된다 (1914px 화면 기준 가로 144px · 세로 22px, 해상도 비율로 조정).
- 점이 체력 줄에서 가로로 크게 벗어나면 박스도 그만큼 밀린다. 확대(zoom)해서 찍으면 정확하다.
- 2026-12-23에 그린 박스(`label`)는 그대로 둔다. 내보낼 때 박스와 점을 모두 쓴다.

## 박스 범위

- 체력바 **틀 전체**: 왼쪽 레벨 상자부터 오른쪽 끝까지, 위아래로 체력·자원 줄을 모두 포함한다.
- 닉네임 줄은 박스에 넣지 않는다. 닉네임을 읽거나 적지 않는다.
- 화면 끝에서 잘린 체력바는 보이는 부분만 박스, 메모에 `hard_case`.
- 겹친 체력바는 각각 따로 박스 (가려진 쪽도 짐작되는 범위로), 메모에 `overlap`.

## YOLO 내보내기

1. Label Studio 프로젝트를 JSON 으로 내보낸다 (작업 목록 → Export → JSON, 또는 API).
2. `python scripts/export_hp_bar_yolo.py <내보내기.json> --val-sessions <세션> --test-sessions <세션>`
   - 클래스: `0 self_hp_bar`, `1 ally_hp_bar`, `2 enemy_hp_bar`. 화면 표시 이름(나/팀/상대)으로 저장된 라벨도 맞춘다.
   - 점은 고정 크기 박스로, 박스는 그대로. `모름` 라벨이나 `not_in_game` 메모가 있는 그림은 뺀다. 라벨이 없는 그림은 빈 txt(체력바 없는 그림)로 넣는다.
   - 결과: `<artifact_root>/vision/datasets/<이름>/` 에 `images/`, `labels/`, `dataset.yaml`, `manifest.json`(원본 해시·나누기·개수·데이터 정책).
   - 경기가 3개 미만이면 세션 단위로 못 나눈다. 그때만 `--split-by fight`(교전 단위, 점수가 부풀 수 있어 참고용).

## 나누기

- 학습·검증·평가는 **세션(경기) 단위**로 나눈다 (`manifest.json` 의 `session_id`). 같은 경기 프레임이 섞이면 성능이 부풀려진다.
- 0.5초 간격 프레임은 서로 비슷하다. 라벨 우선순위는 교전마다 처치 직전(`phase=before_first_kill` 마지막 3초)부터.

## 보관

- 프레임·라벨·내보낸 파일은 `<artifact_root>/vision/` 아래 로컬에만 둔다. 커밋·공유하지 않는다.

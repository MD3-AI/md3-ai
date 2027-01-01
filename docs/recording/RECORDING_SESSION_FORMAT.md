# 녹화 세션 저장 형식 (`RecordingSession`) 초안

- 상태: **초안 v0.2** · 작성: ODK2(A) · 2026-12-22, 0.2 갱신 2026-12-23
- 0.2 변경: `game_events.jsonl` 에 `self_state` 줄(본인 챔피언 체력·자원·사거리) 추가, 키 허용 목록에 `A`(공격 이동)·`S`(정지) 추가, 녹화 종료 때 `sync` 칸 자동 계산. `rec-0.1` 세션도 그대로 읽힌다.
- 범위: [설계서 3.2절](../CHRONOS_COACH_DESIGN.md#32-영상-녹화-파트-2026-12-22-추가) 녹화 파트가 남기는 파일의 구조
- `schemas/` 반영 전 **B 확인 필요** (공통 계약). 지금은 녹화 파트 내부 모델로만 구현: `src/chronos/recording/session_format.py` (형식·검사·공통 계약 변환), `src/chronos/recording/synthetic.py` (합성 세션 생성). 실제 녹화 코드는 아직 없음.
- 관련: [캡처 방식 비교](CAPTURE_OPTIONS.md), 공통 계약 `src/chronos/schemas/contracts.py`

## 1. 설계 원칙

1. **한 시계로 모두 기록한다.** 녹화 프로그램의 단조 증가 시계(세션 시작 = 0, 단위 ms)를 `t_ms` 로 모든 파일에 쓴다. 영상 시각·게임 시각은 이 시계와의 대응으로 나중에 계산한다.
2. **원본은 그대로, 해석은 나중에.** 녹화 중에는 저장만 한다. 경기 ID 찾기, 시각 맞추기, 분석은 경기 종료 후 처리 단계에서 한다.
3. **개인정보를 덜 남긴다.** 정해 둔 게임 키만, 게임 창이 앞에 있을 때만 기록한다. 공식 API 응답에서 Riot ID·소환사 이름 칸은 저장하지 않고 챔피언·팀으로 구분한다.
4. **기존 공통 계약에 바로 연결된다.** 영상 → `VideoArtifact`(`capture_mode = pov_recording`), 시각 대응 → `SyncAnchor`/`SyncMap`.
5. **줄 단위 기록(JSONL).** 녹화가 갑자기 끊겨도 앞부분은 읽을 수 있다.

## 2. 폴더 구조

```
<artifact_root>/recordings/<session_id>/      ← 로컬 전용, 커밋·공유 금지
  session.json         세션 정보 (RecordingSession) — 녹화 시작 시 만들고 종료 시 갱신
  video.mp4            게임 화면 녹화
  inputs.jsonl         마우스·게임 키 입력
  game_events.jsonl    공식 Live Client 기록 (게임 시각, 이벤트, 상태)
  clock.jsonl          시계 기준점 (t_ms ↔ 영상 시각 ↔ 게임 시각)
```

- `session_id` 예: `rec_20261222T153012_7f3a` (시작 시각 + 무작위 4자리). 경기 ID 는 종료 후에야 알 수 있으므로 폴더 이름에 넣지 않는다.
- 모든 경로는 `artifact_root` 기준 상대 경로 (`VideoArtifact.relative_path` 규칙과 같음).

## 3. `session.json` (RecordingSession)

```json
{
  "schema_version": "rec-0.2",
  "session_id": "rec_20261222T153012_7f3a",
  "status": "completed",
  "recorder_version": "0.1.0",
  "config_hash": "sha256:…",
  "started_at_utc": "2026-12-22T06:30:12.481Z",
  "ended_at_utc": "2026-12-22T07:01:40.002Z",
  "capture_mode": "pov_recording",

  "game": {
    "platform_id": "KR",
    "game_id": 8513191177,
    "match_id": "KR_8513191177",
    "patch": "16.24.846.9498",
    "queue_id": 420,
    "map_id": 11,
    "player_team": "red",
    "player_participant_id": 7,
    "resolved_by": "post_game_lcu",
    "resolved_at_utc": "2026-12-22T07:02:05Z"
  },

  "video": {
    "relative_path": "recordings/rec_20261222T153012_7f3a/video.mp4",
    "sha256": "sha256:…",
    "capture_method": "ffmpeg_gfxcapture",
    "encoder": "h264_nvenc",
    "width": 1920, "height": 1080, "fps": 60.0,
    "capture_region_px": [0, 0, 1920, 1080],
    "video_start_t_ms": 412,
    "duration_ms": 1887210,
    "dropped_frames": 3,
    "frames": 113232,
    "duplicated_frames": 410,
    "effective_fps": 59.78
  },

  "inputs": {
    "enabled": true,
    "relative_path": "recordings/rec_20261222T153012_7f3a/inputs.jsonl",
    "method": "polling",
    "poll_hz": 200,
    "foreground_only": true,
    "keys_allowlist": ["Q", "W", "E", "R", "D", "F", "A", "S", "1", "2", "3", "4", "5", "6", "7", "B", "TAB"],
    "coordinate_space": "screen_px",
    "coordinate_origin": "capture_region"
  },

  "game_events": {
    "enabled": true,
    "relative_path": "recordings/rec_20261222T153012_7f3a/game_events.jsonl",
    "source": "live_client_data",
    "poll_hz": 1.0,
    "dropped_fields": ["riotId", "riotIdGameName", "riotIdTagLine", "summonerName"]
  },

  "sync": {
    "relative_path": "recordings/rec_20261222T153012_7f3a/clock.jsonl",
    "status": "aligned",
    "game_time_offset_ms": 23810,
    "fit_residual_ms_p95": 41.0
  },

  "environment": {
    "os_build": "26300",
    "gpu": "NVIDIA …",
    "game_window_mode": "borderless"
  },

  "data_policy": {
    "contains_third_party_info": true,
    "training_allowed": false,
    "share_allowed": false,
    "note": "학습 허용(C6/C7) 합의 전"
  },

  "gaps": [
    {"kind": "focus_lost", "start_t_ms": 801233, "end_t_ms": 815002},
    {"kind": "live_client_unavailable", "start_t_ms": 0, "end_t_ms": 23100}
  ],
  "warnings": []
}
```

### 필드 규칙

| 필드 | 규칙 |
|---|---|
| `status` | `recording` → `completed` / `aborted`(사용자 중지) / `incomplete`(비정상 종료, 파일 일부만). `completed` 는 `ended_at_utc` 필수 |
| `game.*` | 녹화 중에는 대부분 `null`. 종료 후 LCU 또는 Riot API 로 채우고 `resolved_by` 에 방법 기록. 못 찾으면 `null` 유지 + 경고 |
| `game.player_participant_id` | 경기 내부 번호만 저장. Riot ID·PUUID 는 저장하지 않는다 |
| `video.sha256` | 종료 후 계산. `completed` 면 필수 (`VideoArtifact` 필수 칸) |
| `video.audio` | `"game"` 이면 영상에 게임 소리가 들어 있다(2027-01-02 추가, 선택 칸). 없으면 소리 없는 영상이다. 녹화 중에는 `game_sound.wav` 에 따로 적고, 끝난 뒤 영상을 다시 압축하지 않고 붙인 다음 지운다. `sha256` 은 붙인 뒤의 파일로 계산한다. 실패하면 소리 없는 영상을 그대로 두고 경고를 남긴다 |
| `video.capture_region_px` | 게임 창의 실제 픽셀 영역(2027-01-02 부터). 그 전 녹화는 설정값 1920×1080 이 그대로 적혀, 더 큰 화면에서는 그 밖의 마우스가 빠져 있다. 적힌 좌표 자체는 실제 픽셀이다 |
| `video.frames` · `duplicated_frames` · `dropped_frames` · `effective_fps` | 종료 후 FFmpeg `-stats` 마지막 줄에서 채운다(12-23 추가, 선택 칸). 영상은 캡처된 간격 그대로(가변 fps) 저장하고 각 프레임에 실제 시각이 남는다(일정 fps 로 복사해 채우면 느린 PC 에서 인코딩이 밀리는 악순환이 생겨 12-23 실기 후 뺐다). `effective_fps = (frames - duplicated_frames) / 길이`, `duplicated_frames` 는 보통 0. 로딩 화면처럼 화면이 안 바뀌는 구간도 프레임이 적게 나온다. 인코딩 속도가 실시간의 0.95배 미만이면 경고를 남긴다. 영상은 1초 키프레임의 조각 mp4 라 강제 종료돼도 마지막 1초 정도만 잃는다. 읽지 못하면 `null` + 경고. 통계가 있으면 `duration_ms` 도 FFmpeg 값으로 바꾼다 |
| `video.video_start_t_ms` | FFmpeg 가 첫 프레임을 쓴 시점의 `t_ms`. 정확도는 시험 R3 으로 확인 |
| `inputs.keys_allowlist` | 이 목록 밖의 키는 **읽지도 않는다**. 채팅 글자가 남을 수 없게 하는 장치 |
| `sync.status` | 공통 `SyncStatus` 값 (`aligned` / `warning` / `unaligned` / `unavailable`) |
| `data_policy.training_allowed` | 기본 `false`. 합의 전 바꾸지 않는다 |
| `gaps` | 기록이 빈 구간 (게임 창이 뒤로 감, API 응답 없음, 녹화 끊김) |

## 4. `inputs.jsonl`

한 줄에 한 사건. `t_ms` 는 오름차순.

```json
{"t_ms": 30512, "type": "mouse_move", "x": 1210, "y": 644}
{"t_ms": 30530, "type": "mouse_down", "button": "right", "x": 1214, "y": 640}
{"t_ms": 30602, "type": "mouse_up", "button": "right", "x": 1214, "y": 640}
{"t_ms": 30744, "type": "key_down", "key": "Q"}
{"t_ms": 30801, "type": "key_up", "key": "Q"}
{"t_ms": 801233, "type": "focus", "foreground": false}
```

- `type`: `mouse_move` (위치가 바뀔 때만, 최대 `poll_hz`), `mouse_down` / `mouse_up` (`button`: `left` / `right` / `middle`), `key_down` / `key_up` (`key` 는 allowlist 안), `focus` (게임 창 앞/뒤 전환).
- 좌표는 `capture_region` 기준 `screen_px` → 영상 픽셀과 같은 좌표.
- 폴링 방식은 폴링 간격보다 짧은 눌림을 놓칠 수 있다 → 시험 R4 결과를 세션 `warnings` 에 적지 않고 캡처 방식 문서에 기록.

## 5. `game_events.jsonl`

공식 Live Client Data API 를 `poll_hz` 로 읽은 기록. **게임 중에는 저장만** 한다.

```json
{"t_ms": 24100, "kind": "game_time", "game_time_ms": 290}
{"t_ms": 402150, "kind": "event", "event_id": 7, "event_name": "ChampionKill", "event_time_ms": 401870, "payload": {"killer": {"champion": "Jinx", "team": "red"}, "victim": {"champion": "Ahri", "team": "blue"}, "assisters": [{"champion": "Thresh", "team": "red"}]}}
{"t_ms": 24100, "kind": "self_state", "game_time_ms": 290, "payload": {"current_health": 640.0, "max_health": 640.0, "resource_type": "MANA", "resource_value": 300.0, "resource_max": 300.0, "attack_range": 525.0, "move_speed": 330.0, "level": 1}}
{"t_ms": 403100, "kind": "player_state", "players": [{"champion": "Jinx", "team": "red", "level": 9, "is_dead": false, "respawn_timer_s": 0.0, "item_ids": [3031, 3006], "kda": [4, 1, 3], "cs": 112}]}
```

- `game_time`: 매 폴링마다. 시간 맞추기(6절)에 쓴다.
- `self_state` (0.2): 매 폴링마다. **녹화하는 사람 본인 챔피언만** (`activePlayer.championStats`). 본인 화면에 보이는 값이라 시야 등급은 `player_visible`. 화면 체력바 검출의 정답 확인, 사거리 원 그리기에 쓴다. 다른 플레이어의 체력·쿨타임은 API 가 주지도 않고 넣지도 않는다.
- `event`: API 의 `eventdata` 중 새로 나온 것만. API 가 이름으로 주는 칸(`KillerName` 등)은 **같은 응답의 플레이어 목록으로 챔피언·팀으로 바꿔 저장**하고 이름은 버린다.
- `player_state`: 플레이어 목록 요약 (10초마다 등 간격은 설정). 게임 안 점수판(Tab)에서 보이는 정보 범위라 시야 등급은 `player_visible` 로 본다 (B 와 [API 필드 등급표](../policies/API_FIELD_VISIBILITY.md)에 맞춰 확인).

## 6. `clock.jsonl`

```json
{"t_ms": 24100, "video_time_ms": 23688, "game_time_ms": 290, "source": "live_client"}
{"t_ms": 84100, "video_time_ms": 83688, "game_time_ms": 60290, "source": "live_client"}
```

- `video_time_ms = t_ms - video.video_start_t_ms` (프레임 누락이 없다는 가정, R3 으로 확인).
- 경기 종료 후 이 기준점들로 `game_time_ms ≈ video_time_ms + offset` 을 맞추고 잔차를 `sync.fit_residual_ms_p95` 에 기록한다.
- 구현 (0.2, `src/chronos/recording/timeline.py`): 녹화 종료(`RecordingCore.stop()`) 때 자동 계산. 1초 간격 `game_time` 줄을 쓰고, 없으면 `clock.jsonl` 로 계산.
  - 기울기는 1 로 고정하고 offset 은 중앙값. 게임 시각이 멈춘 값(로딩 화면의 0·10ms, 일시정지)은 모두 뺀다.
  - offset 이 1.5초 넘게 바뀌면 구간을 나눈다 (일시정지·재접속). 변환은 구간별로 한다.
  - `aligned`: 구간 1개, 점 3개 이상, 잔차 p95 ≤ 250ms. 그 밖은 `warning`, 점이 없으면 `unavailable`. `game_time_offset_ms` 는 점이 가장 많은 구간 값.
  - 지난 세션 채우기: `python -m chronos.recording.timeline <세션 폴더> [--write]`.
  - 실측 (이 PC, 2026-12-23 세션 5개): 잔차 p95 8.5~16ms, 모두 `aligned`. Live Client 응답 시간만큼(수십 ms) 밀릴 수 있다.
- **영상 시작 지연 (`sync.video_delay_ms`, 0.2):** FFmpeg 를 켠 순간(`video_start_t_ms`)과 영상 0초 사이의 실제 차이. 2026-12-23 실측 0.45~7.4초 (19분 게임에서 7.4초, 로딩 화면 중 시작). 그래서 `video_time_ms = t_ms - video_start_t_ms` 가정은 그대로 쓰면 틀린다.
  - 재는 법 (`src/chronos/recording/hud_clock.py`): 화면 오른쪽 위 게임 시계가 X:59 → (X+1):00 으로 넘어가는 프레임(분·초 숫자가 한꺼번에 바뀜)을 찾고, Live Client 로 예측한 시각과의 차이를 지연으로 본다. 초 숫자 바뀜과도 맞는지 확인하고, 분 경계 2곳 이상이 150ms 안에서 맞아야 쓴다. 글자는 읽지 않는다.
  - 녹화 종료 때 자동으로 잰다 (`RecorderConfig.hud_clock_sync`). 못 재면 `null` + 경고, 지연 0 으로 계산.
  - 지난 세션: `python -m chronos.recording.timeline <세션 폴더> --hud-clock --write`. 손으로 정하려면 `--video-delay-ms`.
  - 확인: 보정 후 예측 게임 10:00·15:00 프레임의 화면 시계가 10:00·15:00 (보정 전 10:07·15:07).
  - `clock.jsonl` 의 `video_time_ms` 는 그대로 'FFmpeg 시작 기준' 값이다. 공통 계약으로 낼 때(`read_anchors`)와 `SessionTimeline` 이 지연을 뺀다.
- 읽는 쪽: `SessionTimeline.load(세션 폴더)` → `video_ms(게임 ms)`, `game_ms(영상 ms)`, `t_ms_from_game()`, `game_ms_from_t()`.
- 공통 계약 연결: 각 줄 → `SyncAnchor(game_time_ms, video_time_ms, source="live_client")`, 묶음 → `SyncMap`.

## 7. 공통 계약과의 연결 (변경 제안 포함)

| 녹화 형식 | 공통 계약 | 변경 필요 |
|---|---|---|
| `video` | `VideoArtifact` (`capture_mode=pov_recording`, `provenance={"session_id": …}`) | 없음 (`CaptureMode` 는 합의 필요 #2-1 항목) |
| `clock.jsonl` | `SyncAnchor`, `SyncMap` | 없음. `source="live_client"` 값 사용 |
| `inputs.jsonl` 사건 | `Evidence` | **제안:** `EvidenceType.INPUT_EVENT = "input_event"` 추가 |
| `game_events.jsonl` 이벤트 | `EventRecord` (출처 표시) | Riot API 타임라인과 중복 시 API 우선. 녹화 쪽은 시각 맞추기에 우선 사용 |
| `session.json` 전체 | 새 계약 `RecordingSession` | **제안:** `schemas/` 에 추가 |

## 8. 검사 규칙 (`check_session_dir()` 로 구현, `tests/unit/test_recording_session_format.py`)

- 각 JSONL 의 `t_ms` 는 0 이상, 오름차순.
- `inputs.jsonl` 의 `key` 는 `keys_allowlist` 안에만 있다. 좌표는 `capture_region` 안이다.
- `game_events.jsonl` 에 Riot ID·소환사 이름 칸이 없다.
- `status = completed` 면 `ended_at_utc`, `video.duration_ms` 가 있다.
- 모든 `relative_path` 는 `artifact_root` 밖으로 나가지 않는다 (`..`, 절대 경로 금지).
- `data_policy.training_allowed` 가 `true` 면 경고 (합의 전).
- 영상 파일이 있고 `sha256` 이 일치한다. `clock.jsonl` 의 `video_time_ms = t_ms - video_start_t_ms`.
- `inputs.foreground_only` 는 `true` 만 허용 (끌 수 없음).
- `schema_version` 은 `rec-0.1`, `rec-0.2` 둘 다 허용.

## 9. B 확인 요청

- [ ] `RecordingSession` 을 `schemas/` 공통 계약으로 둘지, 녹화 파트 내부 형식으로 두고 `VideoArtifact`·`SyncMap` 으로만 내보낼지
- [ ] `EvidenceType.INPUT_EVENT` 추가
- [ ] `player_state` 의 시야 등급(`player_visible`)이 API 필드 등급표와 맞는지
- [ ] 녹화 세션을 DB 에 어떻게 등록할지 (artifacts 테이블 연결)

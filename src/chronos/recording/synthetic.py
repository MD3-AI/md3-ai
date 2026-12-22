"""가짜(합성) 녹화 세션 만들기. 실제 게임·실제 사용자 정보 없이 형식만 검증한다.

영상 파일은 진짜 영상이 아니라 몇 바이트짜리 자리표시 파일이다.
챔피언 이름은 직접 지은 가짜 이름(Alpha, Bravo …)만 쓴다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from chronos.recording.session_format import (
    CLOCK_FILE,
    DEFAULT_KEYS_ALLOWLIST,
    FORMAT_VERSION,
    GAME_EVENTS_FILE,
    INPUTS_FILE,
    SESSION_FILE,
    VIDEO_FILE,
    sha256_file,
)

PLACEHOLDER_VIDEO = b"chronos synthetic placeholder - not a real video\n"


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )


def write_synthetic_session(
    artifact_root: Path,
    session_id: str = "rec_20000101T000000_test",
    *,
    duration_s: int = 60,
    video_start_t_ms: int = 400,
    game_start_t_ms: int = 5000,
) -> Path:
    """규칙을 모두 지키는 합성 세션 폴더를 만들고 그 경로를 돌려준다.

    시간 관계 (예):
    - 녹화 시작 t_ms=0, 첫 프레임 t_ms=400 → video_time = t_ms - 400
    - 게임 시각 0 은 t_ms=5000 → game_time = t_ms - 5000
    """
    rel_dir = f"recordings/{session_id}"
    session_dir = artifact_root / rel_dir
    session_dir.mkdir(parents=True, exist_ok=True)
    end_t = duration_s * 1000

    # 1) 자리표시 영상
    (session_dir / VIDEO_FILE).write_bytes(PLACEHOLDER_VIDEO)

    # 2) 입력: 1초마다 마우스 이동 + 우클릭, 10초마다 Q, 30초에 창 전환
    inputs: list[dict[str, Any]] = []
    for s in range(1, duration_s):
        t = s * 1000
        x, y = 600 + (s * 37) % 700, 300 + (s * 53) % 400
        inputs.append({"t_ms": t, "type": "mouse_move", "x": x, "y": y})
        inputs.append(
            {"t_ms": t + 20, "type": "mouse_down", "button": "right", "x": x, "y": y}
        )
        inputs.append(
            {"t_ms": t + 90, "type": "mouse_up", "button": "right", "x": x, "y": y}
        )
        if s % 10 == 0:
            inputs.append({"t_ms": t + 200, "type": "key_down", "key": "Q"})
            inputs.append({"t_ms": t + 260, "type": "key_up", "key": "Q"})
        if s == 30:
            inputs.append({"t_ms": t + 500, "type": "focus", "foreground": False})
            inputs.append({"t_ms": t + 900, "type": "focus", "foreground": True})
    _write_jsonl(session_dir / INPUTS_FILE, inputs)

    # 3) 공식 이벤트(가짜): 1초마다 게임 시각, 40초쯤 킬 하나, 10초마다 상태
    events: list[dict[str, Any]] = []
    clock: list[dict[str, Any]] = []
    for t in range(game_start_t_ms, end_t, 1000):
        game_ms = t - game_start_t_ms
        events.append({"t_ms": t, "kind": "game_time", "game_time_ms": game_ms})
        if t == game_start_t_ms + 35_000:
            events.append(
                {
                    "t_ms": t + 10,
                    "kind": "event",
                    "event_id": 1,
                    "event_name": "ChampionKill",
                    "event_time_ms": game_ms - 300,
                    "payload": {
                        "killer": {"champion": "Alpha", "team": "red"},
                        "victim": {"champion": "Bravo", "team": "blue"},
                        "assisters": [],
                    },
                }
            )
        if game_ms % 10_000 == 0:
            events.append(
                {
                    "t_ms": t + 20,
                    "kind": "player_state",
                    "players": [
                        {
                            "champion": "Alpha",
                            "team": "red",
                            "level": 1 + game_ms // 20_000,
                        },
                        {"champion": "Bravo", "team": "blue", "level": 1},
                    ],
                }
            )
        # 시계 기준점은 10초마다
        if game_ms % 10_000 == 0:
            clock.append(
                {
                    "t_ms": t,
                    "video_time_ms": t - video_start_t_ms,
                    "game_time_ms": game_ms,
                    "source": "live_client",
                }
            )
    _write_jsonl(session_dir / GAME_EVENTS_FILE, events)
    _write_jsonl(session_dir / CLOCK_FILE, clock)

    # 4) session.json
    session = {
        "schema_version": FORMAT_VERSION,
        "session_id": session_id,
        "status": "completed",
        "recorder_version": "0.0.0-synthetic",
        "config_hash": "sha256:synthetic",
        "started_at_utc": "2000-01-01T00:00:00Z",
        "ended_at_utc": "2000-01-01T00:01:00Z",
        "capture_mode": "pov_recording",
        "game": {
            "match_id": "SYNTH_1",
            "player_team": "red",
            "player_participant_id": 7,
            "resolved_by": "synthetic",
        },
        "video": {
            "relative_path": f"{rel_dir}/{VIDEO_FILE}",
            "sha256": sha256_file(session_dir / VIDEO_FILE),
            "capture_method": "synthetic",
            "width": 1920,
            "height": 1080,
            "fps": 60.0,
            "capture_region_px": [0, 0, 1920, 1080],
            "video_start_t_ms": video_start_t_ms,
            "duration_ms": end_t - video_start_t_ms,
            "dropped_frames": 0,
        },
        "inputs": {
            "enabled": True,
            "relative_path": f"{rel_dir}/{INPUTS_FILE}",
            "method": "polling",
            "poll_hz": 200.0,
            "keys_allowlist": list(DEFAULT_KEYS_ALLOWLIST),
        },
        "game_events": {
            "enabled": True,
            "relative_path": f"{rel_dir}/{GAME_EVENTS_FILE}",
            "poll_hz": 1.0,
            "dropped_fields": ["riotId", "summonerName"],
        },
        "sync": {
            "relative_path": f"{rel_dir}/{CLOCK_FILE}",
            "status": "aligned",
            "game_time_offset_ms": float(game_start_t_ms - video_start_t_ms),
            "fit_residual_ms_p95": 0.0,
        },
        "data_policy": {"note": "합성 데이터"},
        "gaps": [
            {
                "kind": "live_client_unavailable",
                "start_t_ms": 0,
                "end_t_ms": game_start_t_ms,
            },
            {"kind": "focus_lost", "start_t_ms": 30_500, "end_t_ms": 30_900},
        ],
    }
    (session_dir / SESSION_FILE).write_text(
        json.dumps(session, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return session_dir

"""공식 Replay API (게임이 리플레이 재생 중에 `https://127.0.0.1:2999` 로 연다) — Role A.

켜는 법: 롤 설치 폴더 `Config/game.cfg` 의 `[General]` 에 `EnableReplayApi=1`.
끝난 경기의 리플레이 화면만 제어한다 (재생·이동·카메라·게임 자체 녹화).
2026-12-24 확인 (FUTURE_PLAN 10장):
- `render.fogOfWar` 는 켜기/끄기뿐이라 어느 팀 시야인지 못 고른다 → `replay_keys` 의 F1/F2.
- `recording` 은 시작·끝 게임 시각을 받아 webm 으로 녹화한다. 시계 바뀜이 14초 동안
  같은 위상(±25ms)이라 영상 ↔ 게임 시각이 일정하게 맞았다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from chronos.recording.lcu import Transport, _urllib_transport

BASE = "https://127.0.0.1:2999"


@dataclass(frozen=True)
class Playback:
    time_s: float  # 리플레이 화면의 게임 시각 (초)
    length_s: float
    paused: bool
    seeking: bool
    speed: float


class ReplayApi:
    def __init__(self, transport: Transport = _urllib_transport, base: str = BASE):
        self._t = transport
        self._base = base

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        try:
            status, out = self._t(
                method, self._base + path, {"Content-Type": "application/json"}, data
            )
        except OSError:
            return None  # 게임이 아직 안 떴거나 닫힘
        return out if status < 400 else None

    def playback(self) -> Playback | None:
        d = self._call("GET", "/replay/playback")
        if not d or not d.get("length"):
            return None  # 로딩 중에는 404 또는 길이 0
        return Playback(
            time_s=float(d["time"]),
            length_s=float(d["length"]),
            paused=bool(d.get("paused")),
            seeking=bool(d.get("seeking")),
            speed=float(d.get("speed", 1.0)),
        )

    def game_running(self) -> bool:
        """게임(리플레이) 프로세스가 떠서 데이터 API 는 답하는지. 리플레이 제어와 별개."""
        return self._call("GET", "/liveclientdata/gamestats") is not None

    def set_playback(self, **fields: Any) -> Any:
        """time(초)·paused·speed 를 바꾼다."""
        return self._call("POST", "/replay/playback", fields)

    def attach_camera(self, champion_alias: str) -> bool:
        """API 로 카메라를 그 챔피언에 붙인다 (예비 방법).

        2026-12-24 실측: 기본(자동 연출) 카메라에서는 몇 초 뒤 풀린다. 계속 따라가게 하는 것은
        `replay_mode` 의 관전 단축키(수동 카메라 S + 선수 키 두 번). `focus` 모드는 카메라가
        한 자리에 멈췄고, `tps`(3인칭)는 게임이 튕겼다 → 카메라 모드는 바꾸지 않는다.
        """
        r = self._call(
            "POST",
            "/replay/render",
            {
                "cameraMode": "top",
                "selectionName": champion_alias,
                "cameraAttached": True,
            },
        )
        return bool(r and r.get("cameraAttached") and r.get("selectionName"))

    def render(self) -> dict[str, Any] | None:
        return self._call("GET", "/replay/render")

    def start_recording(
        self,
        path: str,
        start_s: float,
        end_s: float,
        *,
        fps: int = 30,
        width: int = 1920,
        height: int = 1080,
    ) -> dict[str, Any] | None:
        return self._call(
            "POST",
            "/replay/recording",
            {
                "recording": True,
                "path": path,
                "codec": "webm",
                "startTime": start_s,
                "endTime": end_s,
                "replaySpeed": 1.0,
                "framesPerSecond": fps,
                "width": width,
                "height": height,
            },
        )

    def recording(self) -> dict[str, Any] | None:
        return self._call("GET", "/replay/recording")

    def stop_recording(self) -> Any:
        return self._call("POST", "/replay/recording", {"recording": False})

    def player_list(self) -> list[dict[str, Any]]:
        """참가자 목록 (이름 포함 → 이벤트에서 이름을 지우는 데만 쓰고 저장하지 않음)."""
        return list(self._call("GET", "/liveclientdata/playerlist") or [])

    def event_data(self) -> list[dict[str, Any]]:
        """리플레이에서 지금까지 일어난 공식 이벤트 (EventTime = 게임 초)."""
        d = self._call("GET", "/liveclientdata/eventdata")
        return list((d or {}).get("Events", []))

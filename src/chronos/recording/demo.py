"""데모용 가짜 부품: 실제 게임·FFmpeg·Windows 없이 녹화 화면 흐름을 보여준다.

이름·챔피언은 지어낸 것이다 (실제 사용자 정보 없음). 영상은 자리표시 파일.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from chronos.recording.inputs import InputSnapshot
from chronos.recording.window_capture import WindowInfo

_CHAMPS = [
    ("Alpha", "CHAOS"),
    ("Bravo", "ORDER"),
    ("Charlie", "CHAOS"),
    ("Delta", "ORDER"),
]
_EVENT_CYCLE = [
    "ChampionKill",
    "ChampionKill",
    "TurretKilled",
    "DragonKill",
    "ChampionKill",
]


class DemoGame:
    """가짜 게임: start_after_s 뒤 시작해 length_s 동안 진행, 그 뒤 끝남 (반복 가능)."""

    def __init__(self, start_after_s: float = 4.0, length_s: float = 90.0):
        self.t0 = time.monotonic() + start_after_s
        self.length_s = length_s

    def restart(self, start_after_s: float = 3.0) -> None:
        self.t0 = time.monotonic() + start_after_s

    def fetch(self) -> dict[str, Any] | None:
        t = time.monotonic() - self.t0
        if t < 0 or t > self.length_s:
            return None
        events = []
        for i in range(int(t // 7)):
            name = _EVENT_CYCLE[i % len(_EVENT_CYCLE)]
            ev: dict[str, Any] = {
                "EventID": i,
                "EventName": name,
                "EventTime": 7.0 * i + 3,
            }
            if name == "ChampionKill":
                k, v = (
                    ("Tester#DEMO", "Other#DEMO")
                    if i % 2 == 0
                    else ("Other#DEMO", "Tester#DEMO")
                )
                ev |= {"KillerName": k, "VictimName": v, "Assisters": ["Third#DEMO"]}
            elif name == "DragonKill":
                ev |= {"KillerName": "Third#DEMO", "DragonType": "Fire", "Stolen": "False",
                       "Assisters": []}  # fmt: skip
            else:
                ev |= {"KillerName": "Minion_T200L1S04N0007", "TurretKilled": "Turret_T1_R_03_A",
                       "Assisters": []}  # fmt: skip
            events.append(ev)
        names = ["Tester#DEMO", "Other#DEMO", "Third#DEMO", "Fourth#DEMO"]
        players = [
            {"riotId": n, "championName": c, "team": team, "level": 1 + int(t // 10),
             "isDead": False, "respawnTimer": 0.0, "items": [{"itemID": 1055}],
             "scores": {"kills": 0, "deaths": 0, "assists": 0, "creepScore": int(t)}}
            for n, (c, team) in zip(names, _CHAMPS, strict=True)
        ]  # fmt: skip
        return {
            "activePlayer": {
                "riotId": "Tester#DEMO",
                "level": 1 + int(t // 90) % 18,
                "championStats": {
                    "currentHealth": 400.0 + 300.0 * abs(((t / 20.0) % 2) - 1),
                    "maxHealth": 700.0,
                    "resourceType": "MANA",
                    "resourceValue": 250.0,
                    "resourceMax": 400.0,
                    "attackRange": 525.0,
                    "moveSpeed": 330.0,
                },
            },
            "allPlayers": players,
            "events": {"Events": events},
            "gameData": {"gameTime": t},
        }


def demo_windows() -> list[WindowInfo]:
    """가짜 창 목록 (영상 창 녹화 카드 확인용)."""
    return [
        WindowInfo(101, "예시 동영상 - 브라우저", "browser.exe"),
        WindowInfo(102, "예시 플레이어", "player.exe"),
        WindowInfo(103, "최소화된 창", "notes.exe", minimized=True),
    ]


class DemoCapture:
    capture_method = "demo"

    def __init__(self, out, log, clock):
        self.out, self.clock, self.started_t_ms, self.warnings = out, clock, None, []

    def start(self) -> None:
        self.out.write_bytes(b"demo placeholder - not a video\n")
        self.started_t_ms = self.clock()

    def alive(self) -> bool:
        return True

    def stop(self, timeout_s: float = 30.0) -> dict[str, Any]:
        return {"exit_code": 0, "killed": False}


class DemoInput:
    """부드럽게 움직이는 마우스 + 가끔 우클릭·스킬 키. 가끔 다른 창으로 전환."""

    def __init__(self, width: int = 1920, height: int = 1080):
        self.w, self.h, self.n = width, height, 0
        self.tx, self.ty, self.x, self.y = width / 2, height / 2, width / 2, height / 2

    def read(self) -> InputSnapshot:
        self.n += 1
        if self.n % 120 == 0 or math.dist((self.x, self.y), (self.tx, self.ty)) < 10:
            self.tx = random.uniform(self.w * 0.15, self.w * 0.85)
            self.ty = random.uniform(self.h * 0.15, self.h * 0.8)
        self.x += (self.tx - self.x) * 0.06
        self.y += (self.ty - self.y) * 0.06
        if 3000 < self.n % 6000 < 3200:  # 약 1초 동안 다른 창
            return InputSnapshot(False)
        buttons = frozenset({"right"}) if self.n % 70 < 6 else frozenset()
        keys = (
            frozenset({"QWER"[(self.n // 300) % 4]})
            if self.n % 300 < 8
            else frozenset()
        )
        return InputSnapshot(True, int(self.x), int(self.y), buttons, keys)

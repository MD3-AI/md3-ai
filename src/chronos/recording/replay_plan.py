"""리플레이에서 어느 구간을 누구 카메라로 찍을지 정한다 (Role A).

경기 기록(킬 시각·위치·참여자)만 보고 계획을 만든다. 게임이나 영상은 필요 없다.

- 가까운 시간 **그리고 가까운 장소**의 킬만 한 교전으로 묶는다. 같은 시간에 두 곳에서 싸우면
  교전이 두 개가 되고, 리플레이를 되감아 따로 찍는다.
- 카메라는 우리 팀 참여자 중 그 교전에서 죽지 않은 사람을 먼저 고른다.
  (따라가던 챔피언이 죽으면 자동 연출 카메라로 넘어가 교전을 놓칠 수 있다.)
- 하이라이트 기준 (A·B 합의 2026-12-29): 멀티킬, 3명 이상 참여, 용·바론 싸움.

지키는 것: 킬 기록은 **어디를 찍을지** 고르는 데만 쓴다. 본인이 없던 교전 영상은 당시 본인 화면에
없던 장면이므로(`on_own_screen=False`) 본인 판단이 틀렸다는 근거로 쓰지 않는다.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

MERGE_GAP_MS = 15_000  # 이 안에 이어진 킬만 같은 교전
MERGE_DISTANCE = 4_500  # 맵 좌표 거리 (협곡 한 변 약 15,000)
BEFORE_MS = 10_000  # 첫 킬 전 (진입 장면)
AFTER_MS = 5_000  # 마지막 킬 뒤
OBJECTIVES = {"DRAGON": "용", "BARON_NASHOR": "바론"}
# 용·바론은 교전 앞뒤로 조금 떨어져 잡히기도 한다
OBJECTIVE_GAP_MS = 20_000
TEAMFIGHT_PEOPLE = 3
SELF_MODE, FIGHTS_MODE, MISSED_MODE = "self", "fights", "missed"


@dataclass(frozen=True)
class KillPoint:
    time_ms: int
    x: float
    y: float
    killer: int  # 참가자 번호, 0 = 포탑·미니언 등
    victim: int
    assists: tuple[int, ...] = ()

    @property
    def people(self) -> set[int]:
        return {p for p in (self.killer, self.victim, *self.assists) if p > 0}


@dataclass
class PlaceFight:
    """한 장소에서 이어진 교전."""

    fight_id: str
    kills: list[KillPoint]
    objectives: list[str] = field(default_factory=list)

    @property
    def start_ms(self) -> int:
        return self.kills[0].time_ms

    @property
    def end_ms(self) -> int:
        return self.kills[-1].time_ms

    @property
    def people(self) -> set[int]:
        return set().union(*(k.people for k in self.kills))

    @property
    def multikill(self) -> bool:
        killers = Counter(k.killer for k in self.kills if k.killer > 0)
        return any(n >= 2 for n in killers.values())

    @property
    def highlights(self) -> list[str]:
        """하이라이트로 볼 이유. 비어 있으면 주요 교전이 아니다."""
        out = ["멀티킬"] if self.multikill else []
        if len(self.people) >= TEAMFIGHT_PEOPLE:
            out.append(f"{len(self.people)}명 참여")
        return out + [f"{OBJECTIVES[o]} 싸움" for o in self.objectives]


@dataclass(frozen=True)
class Clip:
    """찍을 구간 하나: 이 게임 시각 동안 이 참가자에게 카메라를 고정한다."""

    label: str  # self 또는 fight_001 …
    follow: int
    start_s: float
    end_s: float
    on_own_screen: bool = True  # False = 당시 본인 화면에 없던 장면


def read_timeline(
    frames: Iterable[Mapping[str, Any]],
) -> tuple[list[KillPoint], list[tuple[int, float, float, str]]]:
    """경기 타임라인 frames → (챔피언 킬, 용·바론 처치). 시각 순."""
    kills, objectives = [], []
    for f in frames:
        for e in f.get("events") or []:
            pos = e.get("position") or {}
            if "x" not in pos or "y" not in pos:
                continue
            t, x, y = int(e["timestamp"]), float(pos["x"]), float(pos["y"])
            if e.get("type") == "CHAMPION_KILL":
                kills.append(
                    KillPoint(
                        t,
                        x,
                        y,
                        int(e.get("killerId") or 0),
                        int(e.get("victimId") or 0),
                        tuple(int(a) for a in e.get("assistingParticipantIds") or ()),
                    )
                )
            elif (
                e.get("type") == "ELITE_MONSTER_KILL"
                and e.get("monsterType") in OBJECTIVES
            ):
                objectives.append((t, x, y, e["monsterType"]))
    return sorted(kills, key=lambda k: k.time_ms), sorted(objectives)


def group_by_place(
    kills: Iterable[KillPoint],
    objectives: Iterable[tuple[int, float, float, str]] = (),
) -> list[PlaceFight]:
    groups: list[list[KillPoint]] = []
    for k in sorted(kills, key=lambda k: k.time_ms):
        near = [
            (math.dist((k.x, k.y), (g[-1].x, g[-1].y)), i)
            for i, g in enumerate(groups)
            if k.time_ms - g[-1].time_ms <= MERGE_GAP_MS
        ]
        distance, i = min(near, default=(math.inf, -1))
        if distance <= MERGE_DISTANCE:
            groups[i].append(k)
        else:
            groups.append([k])
    fights = [PlaceFight(f"fight_{i:03d}", g) for i, g in enumerate(groups, 1)]
    for t, x, y, name in objectives:
        for f in fights:
            in_time = f.start_ms - OBJECTIVE_GAP_MS <= t <= f.end_ms + OBJECTIVE_GAP_MS
            near_place = any(
                math.dist((x, y), (k.x, k.y)) <= MERGE_DISTANCE for k in f.kills
            )
            if in_time and near_place and name not in f.objectives:
                f.objectives.append(name)
    return fights


def choose_camera(fight: PlaceFight, team: set[int]) -> int | None:
    """우리 팀 참여자 중 카메라를 붙일 사람. 우리 팀이 없으면 None (안개라 안 보일 수 있음)."""
    ours = fight.people & team
    if not ours:
        return None
    died_at = {k.victim: k.time_ms for k in fight.kills}
    joined = Counter(p for k in fight.kills for p in k.people)
    # 안 죽은 사람 > 늦게 죽은 사람 > 많이 관여한 사람 > 번호 순
    return min(ours, key=lambda p: (-died_at.get(p, math.inf), -joined[p], p))


def plan_clips(
    fights: Iterable[PlaceFight],
    *,
    me: int,
    team: set[int],
    game_end_s: float,
    mode: str = MISSED_MODE,
) -> list[Clip]:
    """self: 본인 시점 전체 / fights: 주요 교전 전부 / missed: 본인이 관여하지 않은 주요 교전만."""
    if mode == SELF_MODE:
        return [Clip(SELF_MODE, me, 0.0, game_end_s)]
    if mode not in (FIGHTS_MODE, MISSED_MODE):
        raise ValueError(f"모르는 방식: {mode}")
    clips = []
    for f in fights:
        mine = me in f.people
        if not f.highlights or (mode == MISSED_MODE and mine):
            continue
        camera = choose_camera(f, team)
        if camera is None:
            continue
        start = max(0.0, (f.start_ms - BEFORE_MS) / 1000)
        end = min(game_end_s, (f.end_ms + AFTER_MS) / 1000)
        if end > start:
            clips.append(Clip(f.fight_id, camera, start, end, on_own_screen=mine))
    return clips

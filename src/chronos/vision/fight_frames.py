"""녹화 세션에서 한타(교전) 순간의 프레임을 고르는 도구 (Role A).

쉬운 설명:
- 녹화 중 저장한 공식 이벤트(game_events.jsonl)에서 챔피언 처치(ChampionKill)를 찾는다.
- 15초 안에 이어진 처치는 한 교전으로 묶는다.
- 교전마다 "첫 처치 10초 전 ~ 마지막 처치 3초 후" 를 0.5초 간격으로 뽑을 시각을 만든다.
- 이벤트 시각은 게임 시각이라, 시간 맞추기(recording/timeline.py)로 영상 시각으로 바꾼다.

지키는 것:
- 본인 시점 녹화(POV)만 다룬다. 프레임은 그 순간 녹화한 사람이 실제로 본 화면이다.
- 이벤트는 '어느 구간을 볼지' 고르는 데만 쓴다. 처치 결과(미래 정보)를 그 직전 장면의
  판단 근거로 쓰는 일은 여기서 하지 않는다 (phase 칸으로 처치 전/후를 구분해 둔다).
- 결과 프레임에는 다른 플레이어 닉네임이 보일 수 있다. 로컬에만 두고 커밋·공유하지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from chronos.recording.session_format import GAME_EVENTS_FILE, iter_jsonl
from chronos.recording.timeline import SessionTimeline

KILL_EVENT = "ChampionKill"


@dataclass(frozen=True)
class FightParams:
    before_ms: int = 10_000  # 첫 처치 전 (진입·자리 잡기 보기)
    after_ms: int = 3_000  # 마지막 처치 후
    step_ms: int = 500
    merge_gap_ms: int = 15_000  # 이 안에 이어진 처치는 같은 교전
    min_kills: int = 1  # 이보다 적은 처치 교전은 건너뜀 (2 로 하면 '한타'만)


@dataclass
class Kill:
    event_id: int
    game_time_ms: int
    killer_team: str | None
    victim_team: str | None
    participants: int  # 처치자 + 도움 수 (교전 규모 대략)


@dataclass
class Fight:
    fight_id: str
    kills: list[Kill] = field(default_factory=list)

    @property
    def start_game_ms(self) -> int:
        return self.kills[0].game_time_ms

    @property
    def end_game_ms(self) -> int:
        return self.kills[-1].game_time_ms

    def summary(self) -> dict[str, Any]:
        teams = [k.victim_team for k in self.kills]
        return {
            "fight_id": self.fight_id,
            "kill_event_ids": [k.event_id for k in self.kills],
            "kills": len(self.kills),
            "first_kill_game_ms": self.start_game_ms,
            "last_kill_game_ms": self.end_game_ms,
            "victims_by_team": {t or "unknown": teams.count(t) for t in set(teams)},
            "max_participants": max(k.participants for k in self.kills),
        }


@dataclass(frozen=True)
class FrameRequest:
    """뽑을 프레임 한 장의 정보 (아직 이미지 없음)."""

    fight_id: str
    game_time_ms: int
    video_time_ms: int | None  # 시간 맞추기 실패면 None
    rel_first_kill_ms: int  # 첫 처치 기준 상대 시각 (음수 = 처치 전)
    phase: str  # before_first_kill / during / after_last_kill


def read_kills(session_dir: Path) -> list[Kill]:
    """game_events.jsonl 에서 챔피언 처치만 게임 시각 순으로."""
    path = session_dir / GAME_EVENTS_FILE
    if not path.is_file():
        return []
    kills: list[Kill] = []
    for _, r in iter_jsonl(path):
        if r.get("kind") != "event" or r.get("event_name") != KILL_EVENT:
            continue
        if r.get("event_time_ms") is None:
            continue
        p = r.get("payload") or {}
        kills.append(
            Kill(
                event_id=int(r["event_id"]),
                game_time_ms=int(r["event_time_ms"]),
                killer_team=(p.get("killer") or {}).get("team"),
                victim_team=(p.get("victim") or {}).get("team"),
                participants=1 + len(p.get("assisters") or []),
            )
        )
    kills.sort(key=lambda k: (k.game_time_ms, k.event_id))
    return kills


def group_fights(kills: list[Kill], params: FightParams | None = None) -> list[Fight]:
    p = params or FightParams()
    groups: list[list[Kill]] = []
    for k in kills:
        if groups and k.game_time_ms - groups[-1][-1].game_time_ms <= p.merge_gap_ms:
            groups[-1].append(k)
        else:
            groups.append([k])
    fights = [g for g in groups if len(g) >= p.min_kills]
    return [Fight(fight_id=f"fight_{i:03d}", kills=g) for i, g in enumerate(fights, 1)]


def plan_frames(
    fights: list[Fight], timeline: SessionTimeline, params: FightParams | None = None
) -> list[FrameRequest]:
    """교전마다 뽑을 시각 목록. 겹치는 교전 구간도 교전별로 따로 둔다."""
    p = params or FightParams()
    out: list[FrameRequest] = []
    for f in fights:
        start = max(0, f.start_game_ms - p.before_ms)
        for g in range(start, f.end_game_ms + p.after_ms + 1, p.step_ms):
            if g < f.start_game_ms:
                phase = "before_first_kill"
            elif g <= f.end_game_ms:
                phase = "during"
            else:
                phase = "after_last_kill"
            out.append(
                FrameRequest(
                    fight_id=f.fight_id,
                    game_time_ms=g,
                    video_time_ms=timeline.video_ms(g),
                    rel_first_kill_ms=g - f.start_game_ms,
                    phase=phase,
                )
            )
    return out

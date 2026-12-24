"""녹화 세션에서 내 사망 장면을 골라 판단 시점을 정한다 (WORK_PLAN_B 06 중 사망 부분).

- 사망 이벤트는 어느 장면을 볼지 고르는 데만 쓴다. 판단 시점 이후의 정보이므로
  Scene.evidence_ids 에 넣지 않고 SelectedScene 에 따로 둔다.
- 세션에는 내 팀만 있고 내 챔피언은 없다. 본인 체력이 0이 된 순간과 같은 팀의 사망
  이벤트를 대조해 찾는다. 하나로 정해지지 않으면 추측하지 않고 보류한다.

제한: 게임에서 죽는 순간 Live Client 의 본인 체력이 0으로 기록되는지는 실제 녹화로
확인하지 않았다. 체력 기록이 없는 rec-0.1 세션은 챔피언을 직접 지정해야 한다.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from chronos.preprocessing.synchronizer import SyncResult, synchronize
from chronos.recording.session_format import (
    GAME_EVENTS_FILE,
    GameEventLine,
    iter_jsonl,
    load_session,
)
from chronos.schemas import Scene, SceneType, SyncStatus, VideoStatus

VERSION = "death-v1"
# 사망 몇 ms 전을 판단 시점으로 볼지. 검수 전 실험값이다
DECISION_LEAD_MS = 10_000
CONTEXT_BEFORE_MS = 15_000  # 판단 전
OUTCOME_AFTER_MS = 5_000  # 사망 후 (결과 설명에만 사용)
MAX_SCENES = 5
# 본인 체력은 약 1초마다 기록된다. 한 번 빠져도 대조할 수 있는 폭
HEALTH_WINDOW_MS = 2_500


@dataclass(frozen=True)
class Death:
    event_id: int
    game_time_ms: int
    champion: str


@dataclass(frozen=True)
class SelectedScene:
    scene: Scene
    death_event_id: int
    death_ms: int
    decision_video_ms: int | None  # 시각이 검증되지 않은 장면이면 None


@dataclass
class Selection:
    champion: str | None
    scenes: list[SelectedScene] = field(default_factory=list)
    omitted: int = 0  # 최대 개수를 넘어 뺀 장면 수
    hold_reason: str | None = None


def read_events(
    session_dir: Path, team: str
) -> tuple[list[Death], list[tuple[int, float]]]:
    """(우리 팀 사망, 본인 체력 (게임 시각, 체력)). 모두 게임 시각 순."""
    deaths: dict[int, Death] = {}
    health: list[tuple[int, float]] = []
    path = session_dir / GAME_EVENTS_FILE
    if not path.is_file():
        return [], []
    for _, raw in iter_jsonl(path):
        row = GameEventLine.from_dict(raw)
        if row.kind == "self_state" and row.game_time_ms is not None:
            hp = row.payload.get("current_health")
            if type(hp) in (int, float):
                health.append((row.game_time_ms, hp))
        elif row.event_name == "ChampionKill" and row.event_time_ms is not None:
            victim = row.payload.get("victim") or {}
            if victim.get("team") == team and victim.get("champion"):
                deaths[row.event_id] = Death(
                    row.event_id, row.event_time_ms, victim["champion"]
                )
    return (
        sorted(deaths.values(), key=lambda d: (d.game_time_ms, d.event_id)),
        sorted(health),
    )


def _health_dropped(at_ms: int, health: list[tuple[int, float]]) -> bool | None:
    """사망 시각 앞은 살아 있고 뒤는 체력 0인가. 앞뒤 기록이 없으면 None."""
    before = [hp for t, hp in health if at_ms - HEALTH_WINDOW_MS <= t < at_ms]
    after = [hp for t, hp in health if at_ms <= t <= at_ms + HEALTH_WINDOW_MS]
    if not before or not after:
        return None
    return any(hp > 0 for hp in before) and any(hp <= 0 for hp in after)


def find_champion(deaths: list[Death], health: list[tuple[int, float]]) -> str | None:
    """모든 사망이 내 체력 기록과 맞고, 맞은 횟수가 가장 많은 챔피언 하나."""
    matched: Counter[str] = Counter()
    wrong: set[str] = set()
    for d in deaths:
        dropped = _health_dropped(d.game_time_ms, health)
        if dropped:
            matched[d.champion] += 1
        elif dropped is False:
            wrong.add(d.champion)
    ranked = [(c, n) for c, n in matched.most_common() if c not in wrong]
    if not ranked or (len(ranked) > 1 and ranked[0][1] == ranked[1][1]):
        return None
    # 내 체력이 0이 된 횟수를 다 설명하지 못하면 우연히 함께 죽은 동료일 수 있다
    zeros = sum(a[1] > 0 >= b[1] for a, b in pairwise(health))
    if ranked[0][1] < zeros:
        return None
    return ranked[0][0]


def _decision_ms(death_ms: int, health: list[tuple[int, float]]) -> int:
    """사망 전 일정 시각. 그때 아직 부활 전이면 살아난 첫 기록으로 늦춘다."""
    decision = max(0, death_ms - DECISION_LEAD_MS)
    past = [hp for t, hp in health if t <= decision]
    if past and past[-1] <= 0:
        return next(
            (t for t, hp in health if decision < t < death_ms and hp > 0), decision
        )
    return decision


def select_death_scenes(
    session_dir: Path, sync: SyncResult, *, champion: str | None = None
) -> Selection:
    """내 사망 장면을 시간순으로 고른다. 최대 개수를 넘으면 영상을 쓸 수 있는 장면이 먼저다."""
    session = load_session(session_dir)
    team = session.game.player_team
    if team is None:
        return Selection(champion, hold_reason="내 팀을 알 수 없음")
    deaths, health = read_events(session_dir, team)
    if not deaths:
        return Selection(champion, hold_reason="우리 팀 사망 기록 없음")
    champion = champion or find_champion(deaths, health)
    if champion is None:
        return Selection(
            None,
            hold_reason="내 사망을 특정하지 못함 (사망하지 않았거나 체력 기록 부족)",
        )

    # 경기 ID 를 아직 못 찾은 녹화는 세션 ID 로 구분한다
    match_id = session.game.match_id or session.session_id
    me = session.game.player_participant_id
    has_video = (session_dir / Path(session.video.relative_path).name).is_file()
    found = []
    for d in deaths:
        if d.champion != champion:
            continue
        decision = _decision_ms(d.game_time_ms, health)
        start = max(0, decision - CONTEXT_BEFORE_MS)
        end = d.game_time_ms + OUTCOME_AFTER_MS
        ready = has_video and sync.covers(start, end)
        scene = Scene(
            match_id=match_id,
            scene_id=str(
                uuid5(
                    NAMESPACE_URL,
                    f"chronos:scene:{match_id}:{VERSION}:{d.event_id}:{decision}",
                )
            ),
            scene_type=SceneType.DEATH,
            start_ms=start,
            decision_ms=decision,
            end_ms=end,
            subject_participant_ids=[] if me is None else [me],
            video_status=VideoStatus.AVAILABLE if has_video else VideoStatus.MISSING,
            sync_status=SyncStatus.ALIGNED if ready else SyncStatus.UNALIGNED,
        )
        found.append(
            SelectedScene(
                scene,
                d.event_id,
                d.game_time_ms,
                sync.video_ms(decision) if ready else None,
            )
        )
    if not found:
        return Selection(champion, hold_reason="지정한 챔피언의 사망 기록 없음")
    kept = sorted(found, key=lambda s: s.decision_video_ms is None)[:MAX_SCENES]
    kept.sort(key=lambda s: s.death_ms)
    return Selection(champion, kept, omitted=len(found) - len(kept))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화에서 내 사망 장면 고르기 (읽기 전용)")
    ap.add_argument("session", type=Path, help="세션 폴더 (rec_...)")
    ap.add_argument("--champion", help="자동으로 못 찾을 때 내 챔피언 (기록된 이름)")
    args = ap.parse_args(argv)
    sync = synchronize(args.session, artifact_id=args.session.name)
    result = select_death_scenes(args.session, sync, champion=args.champion)
    print(
        json.dumps(
            {
                "champion": result.champion,
                "hold_reason": result.hold_reason,
                "omitted": result.omitted,
                "scenes": [
                    {
                        "death_event_id": s.death_event_id,
                        "death_ms": s.death_ms,
                        "decision_video_ms": s.decision_video_ms,
                        "scene": s.scene.to_dict(),
                    }
                    for s in result.scenes
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if result.scenes else 1


if __name__ == "__main__":
    raise SystemExit(main())

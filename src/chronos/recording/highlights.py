"""녹화 하나에서 본인 하이라이트를 골라 짧은 영상으로 자른다 (Role A).

게임 중 녹화와 리플레이 본인 시점 녹화에 모두 쓴다. 새로 찍지 않고 있는 영상을 자른다.
기준 (A·B 합의 2026-12-29): 멀티킬, 3명 이상 참여한 교전, 용·바론 싸움. 여기에 더해
본인이 킬이나 도움을 올린 교전만 고른다 (죽기만 한 장면은 피드백용이지 하이라이트가 아님).

결과에는 다른 플레이어 닉네임이 보인다. 로컬에만 두고 공유·커밋하지 않는다.

사용:
  python -m chronos.recording.highlights rec_20261229T051746_a000 --me 키아나 [--top 6] [--timeline tl.json]
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from chronos.paths import artifact_root
from chronos.recording import effects
from chronos.recording.canvas import ChampionArt, Hands
from chronos.recording.ffmpeg_capture import find_ffmpeg
from chronos.recording.session_format import GAME_EVENTS_FILE, iter_jsonl
from chronos.recording.timeline import SessionTimeline

# 게임이 만든 영상 폴더 Highlights 와 겹치지 않는 이름 (Windows 는 대소문자를 구분하지 않음)
OUT_DIR = "highlight_clips"
ART_DIR = "champion_art"  # 내려받은 챔피언 그림. 이 PC 에만 둔다
MERGE_GAP_MS = 15_000
OBJECTIVE_GAP_MS = 20_000
BEFORE_MS, AFTER_MS = 8_000, 4_000
# 영상에는 내가 잡거나 도운 순간 둘레만 남긴다
CUT_BEFORE_MS, CUT_AFTER_MS, CUT_JOIN_MS = 4_200, 2_000, 2_000
PEOPLE_MIN = 3
OBJECTIVES = {"DragonKill": "용", "BaronKill": "바론"}
TIMELINE_OBJECTIVES = {"DRAGON": "용", "BARON_NASHOR": "바론"}


@dataclass(frozen=True)
class NamedKill:
    """킬 하나. 사람은 이름이 아니라 챔피언으로 구분한다."""

    time_ms: int
    killer: str | None
    victim: str | None
    assists: frozenset[str] = frozenset()

    @property
    def people(self) -> set[str]:
        return {p for p in (self.killer, self.victim, *self.assists) if p}


@dataclass
class Highlight:
    kills: list[NamedKill]
    me: str
    objectives: list[str] = field(default_factory=list)

    @property
    def start_ms(self) -> int:
        return max(0, self.kills[0].time_ms - BEFORE_MS)

    @property
    def end_ms(self) -> int:
        return self.kills[-1].time_ms + AFTER_MS

    @property
    def my_kills(self) -> int:
        return sum(k.killer == self.me for k in self.kills)

    @property
    def my_assists(self) -> int:
        return sum(self.me in k.assists for k in self.kills)

    @property
    def people(self) -> set[str]:
        return set().union(*(k.people for k in self.kills))

    @property
    def score(self) -> int:
        """많이 올린 장면을 앞에 둔다. 실력 점수가 아니라 고르는 순서일 뿐이다."""
        return (
            3 * self.my_kills
            + self.my_assists
            + 3 * (self.my_kills >= 2)
            + 2 * len(self.objectives)
            + (len(self.people) >= 6)
        )

    @property
    def title(self) -> str:
        t = self.kills[0].time_ms // 1000
        parts = [f"{t // 60}:{t % 60:02d}"]
        if self.my_kills >= 2:
            parts.append(f"{self.my_kills}킬")
        elif self.my_kills:
            parts.append("킬")
        if self.my_assists:
            parts.append(f"도움 {self.my_assists}")
        parts += [f"{o} 싸움" for o in self.objectives]
        return " · ".join([*parts, f"{len(self.people)}명 교전"])


def read_moments(
    session_dir: Path,
) -> tuple[list[NamedKill], list[tuple[int, str]], set[str]]:
    """이벤트 파일 → (챔피언 킬, 용·바론 처치, 나온 챔피언). 시각 순."""

    def champ(p) -> str | None:
        return (p or {}).get("champion")

    kills, objectives = [], []
    for _, r in iter_jsonl(session_dir / GAME_EVENTS_FILE):
        if r.get("kind") != "event" or r.get("event_time_ms") is None:
            continue
        t, p = int(r["event_time_ms"]), r.get("payload") or {}
        if r.get("event_name") == "ChampionKill":
            helpers = frozenset(filter(None, map(champ, p.get("assisters") or [])))
            kills.append(NamedKill(t, champ(p.get("killer")), champ(p.get("victim")), helpers))  # fmt: skip
        elif r.get("event_name") in OBJECTIVES:
            objectives.append((t, OBJECTIVES[r["event_name"]]))
    kills.sort(key=lambda k: k.time_ms)
    return kills, sorted(objectives), set().union(*(k.people for k in kills), set())


def timeline_objectives(
    frames: Iterable[Mapping[str, Any]],
) -> list[tuple[int, str]]:
    """리플레이 이벤트에는 용·바론이 빠져 있어 경기 타임라인에서 채운다."""
    return sorted(
        (int(e["timestamp"]), TIMELINE_OBJECTIVES[e["monsterType"]])
        for f in frames
        for e in f.get("events") or []
        if e.get("type") == "ELITE_MONSTER_KILL"
        and e.get("monsterType") in TIMELINE_OBJECTIVES
    )


def find_highlights(
    kills: Iterable[NamedKill], objectives: Iterable[tuple[int, str]], me: str
) -> list[Highlight]:
    """이벤트에는 장소가 없어서, 시간이 가깝고 같은 사람이 나오는 킬을 한 교전으로 본다."""
    groups: list[list[NamedKill]] = []
    for k in sorted(kills, key=lambda k: k.time_ms):
        for g in reversed(groups):
            near = k.time_ms - g[-1].time_ms <= MERGE_GAP_MS
            if near and k.people & set().union(*(q.people for q in g)):
                g.append(k)
                break
        else:
            groups.append([k])
    out = []
    for g in groups:
        h = Highlight(g, me)
        if not (h.my_kills or h.my_assists):
            continue
        for t, name in objectives:
            near = g[0].time_ms - OBJECTIVE_GAP_MS <= t <= g[-1].time_ms + OBJECTIVE_GAP_MS  # fmt: skip
            if near and name not in h.objectives:
                h.objectives.append(name)
        if h.my_kills >= 2 or len(h.people) >= PEOPLE_MIN or h.objectives:
            out.append(h)
    return out


def pick_top(items: list[Highlight], top: int) -> list[Highlight]:
    """점수 순으로 top 개를 고른 뒤 다시 시간 순으로 둔다."""
    best = sorted(items, key=lambda h: (-h.score, h.start_ms))[:top]
    return sorted(best, key=lambda h: h.start_ms)


def best_last(items: list[Highlight]) -> list[Highlight]:
    """시간 순으로 두되 가장 잘한 장면은 맨 끝으로 보낸다."""
    if not items:
        return []
    best = max(items, key=lambda h: (h.score, h.my_kills))
    return [h for h in items if h is not best] + [best]


def cuts(times_ms: Iterable[int]) -> list[tuple[int, int]]:
    """처치 시각들 → 보여 줄 구간. 가까우면 한 구간으로 잇고, 멀면 사이를 건너뛴다."""
    out: list[tuple[int, int]] = []
    for t in sorted(times_ms):
        a, b = max(0, t - CUT_BEFORE_MS), t + CUT_AFTER_MS
        if out and a - out[-1][1] <= CUT_JOIN_MS:
            out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def to_scene(h: Highlight, line: SessionTimeline) -> effects.Scene | None:
    """교전 하나 → 영상 시각으로 바꾼 장면. 내가 잡거나 도운 처치만 쓴다."""
    kills = []
    for k in h.kills:
        at = line.video_ms(k.time_ms)
        if at is not None and (k.killer == h.me or h.me in k.assists):
            mine = k.killer == h.me
            kills.append(effects.Kill(at, k.killer or "", k.victim or "", mine))
    if not kills:
        return None
    return effects.Scene(tuple(cuts(k.at_ms for k in kills)), h.title, tuple(kills))


def game_stats(kills: Iterable[NamedKill], me: str) -> list[tuple[str, str]]:
    """끝 화면에 적는 그 판 전체 기록."""
    kills = list(kills)
    mine = [k.time_ms for k in kills if k.killer == me]
    out = [("처치", str(len(mine))), ("도움", str(sum(me in k.assists for k in kills)))]
    best = max(effects.streaks(mine), default=0)
    if best >= 2:
        out.append(("최고 기록", effects.WORDS[best - 1]))
    return out


def build(
    session_dir: Path,
    me: str,
    *,
    top: int = 6,
    frames: Iterable[Mapping[str, Any]] | None = None,
    root: Path | None = None,
    on_step: Callable[[str], None] = lambda _m: None,
    wait: Callable[[], None] = lambda: None,
) -> tuple[Path | None, list[Highlight]]:
    """frames 는 경기 타임라인 (리플레이 녹화의 용·바론 표시용, 없어도 됨)."""
    kills, objectives, champions = read_moments(session_dir)
    if me not in champions:
        raise ValueError(f"'{me}' 이(가) 킬 기록에 없음. 가능한 챔피언: {', '.join(sorted(champions))}")  # fmt: skip
    if frames is not None:
        objectives = timeline_objectives(frames)
    line = SessionTimeline.load(session_dir)
    picked, scenes = [], []
    for h in best_last(pick_top(find_highlights(kills, objectives, me), top)):
        scene = to_scene(h, line)
        if scene is None:
            continue  # 영상에 없는 구간
        picked.append(h)
        scenes.append(scene)
    if not scenes:
        return None, []
    if len(scenes) > 1:
        scenes[-1] = replace(scenes[-1], best=True)
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError("FFmpeg 를 찾지 못함")
    video = next(session_dir.glob("video.*"))
    home = root or artifact_root()
    out = home / OUT_DIR / session_dir.name
    result = effects.render(
        video,
        scenes,
        out,
        ffmpeg,
        on_step,
        me=me,
        hands=Hands.load(session_dir, line, video),
        art=ChampionArt(home / ART_DIR),
        stats=game_stats(kills, me),
        wait=wait,
    )
    rows = [
        {"file": f"clip_{i:02d}.mp4", "title": h.title, "start_game_ms": h.start_ms,
         "end_game_ms": h.end_ms, "score": h.score}
        for i, h in enumerate(picked, 1)
    ]  # fmt: skip
    data = {"session_id": session_dir.name, "champion": me, "share_allowed": False, "clips": rows}  # fmt: skip
    (out / "highlights.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result, picked


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="녹화에서 본인 하이라이트 영상 만들기")
    p.add_argument("session", help="녹화 ID")
    p.add_argument("--me", required=True, help="본인 챔피언 이름 (예: 키아나)")
    p.add_argument("--top", type=int, default=6, help="장면 수 (기본 6)")
    p.add_argument("--timeline", type=Path, help="경기 타임라인 json (용·바론 표시용)")
    a = p.parse_args(argv)
    session_dir = artifact_root() / "recordings" / a.session
    frames = None
    if a.timeline:
        frames = json.loads(a.timeline.read_text(encoding="utf-8"))["frames"]
    out, items = build(session_dir, a.me, top=a.top, frames=frames)
    for h in items:
        print(f"{h.title} (점수 {h.score})")
    print(out or "하이라이트로 고를 장면이 없음")
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(main())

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
import zlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from chronos.paths import artifact_root
from chronos.recording import effects, music
from chronos.recording.canvas import ChampionArt, Hands, Letters, read_frames
from chronos.recording.ffmpeg_capture import find_ffmpeg
from chronos.recording.nametags import Look, NameTags, dead_spans, name_tags
from chronos.recording.session_format import GAME_EVENTS_FILE, iter_jsonl
from chronos.recording.timeline import SessionTimeline

# 게임이 만든 영상 폴더 Highlights 와 겹치지 않는 이름 (Windows 는 대소문자를 구분하지 않음)
OUT_DIR = "highlight_clips"
ART_DIR = "champion_art"  # 내려받은 챔피언 그림. 이 PC 에만 둔다
MERGE_GAP_MS = 15_000
OBJECTIVE_GAP_MS = 20_000
BEFORE_MS, AFTER_MS = 8_000, 4_000
LEARN_EVERY_S = 3  # 닉네임을 익히려고 경기 전체에서 화면을 뽑는 간격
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


def to_moment(h: Highlight, line: SessionTimeline, order: Mapping[int, int], *, helped: bool) -> effects.Moment | None:  # fmt: skip
    """교전 하나 → 영상 시각으로 바꾼 내 처치들. helped 면 도운 처치를 쓴다."""
    kills = []
    for k in h.kills:
        if (h.me in k.assists) if helped else (k.killer == h.me):
            at = line.video_ms(k.time_ms)
            if at is not None:
                kills.append(effects.Kill(at, k.victim or "", order.get(k.time_ms, 0)))
    return effects.Moment(tuple(kills)) if kills else None


def game_stats(kills: Iterable[NamedKill], me: str) -> list[tuple[str, str]]:
    """끝 화면에 적는 그 판 전체 기록."""
    kills = list(kills)
    mine = [k.time_ms for k in kills if k.killer == me]
    out = [("처치", str(len(mine))), ("도움", str(sum(me in k.assists for k in kills)))]
    best = max(effects.streaks(mine), default=0)
    if best >= 2:
        out.append(("최고 기록", effects.WORDS[best - 1]))
    return out


def learn_tags(
    session_dir: Path,
    video: Path,
    line: SessionTimeline,
    me: str,
    look: Look,
    letters: Letters,
    ffmpeg: str,
    wait: Callable[[], None] = lambda: None,
) -> NameTags:
    """경기 전체를 훑어 이름표마다 어느 챔피언인지 알아낸다."""
    teams: dict[str, set[str]] = {}
    kills, states = [], []
    for _, r in iter_jsonl(session_dir / GAME_EVENTS_FILE):
        if r.get("kind") == "player_state":
            at = int(r["t_ms"]) - line.video_start_t_ms
            people = r.get("players") or []
            for p in people:
                if p.get("team") and p.get("champion"):
                    teams.setdefault(p["team"], set()).add(p["champion"])
            dead = {p["champion"]: p.get("respawn_timer_s") or 0.0 for p in people if p.get("is_dead")}  # fmt: skip
            states.append((at, dead))
        elif r.get("event_name") == "ChampionKill" and r.get("event_time_ms") is not None:  # fmt: skip
            who = ((r.get("payload") or {}).get("victim") or {}).get("champion")
            at = line.video_ms(int(r["event_time_ms"]))
            if who and at is not None:
                kills.append((at, who))
    tags = NameTags(look, letters, me)
    ours = next((t for t, people in teams.items() if me in people), None)
    if ours is None or len(teams) != 2:
        return tags  # 편을 모르면 이름을 정하지 않고 모두 가린다

    def frames():
        source = read_frames(ffmpeg, video, 0, 3 * 3_600_000, 1 / LEARN_EVERY_S, rough=True)  # fmt: skip
        for n, f in enumerate(source):
            wait()
            at = n * LEARN_EVERY_S * 1000
            if line.game_ms(at) is not None:
                yield at, f

    tags.learn(frames())
    sides = {"us": sorted(teams.pop(ours)), "them": sorted(next(iter(teams.values())))}
    name_tags(tags.tags, sides, dead_spans(kills, states), me)
    return tags


def default_look() -> Look | None:
    """학습한 체력바 모델. 모델 파일이 없으면 None (닉네임을 바꾸지 않는다)."""
    from chronos.api.clip_coach import VIEWS, bar_detector, placed_units
    from chronos.features.clip_facts import snapshot
    from chronos.vision.onnx_health_bars import OnnxScreenBarDetector

    detector = bar_detector()
    if not isinstance(detector, OnnxScreenBarDetector):
        return None
    return lambda f: placed_units(snapshot(0, f, detector, VIEWS["live"], None), f)


def build(
    session_dir: Path,
    me: str,
    *,
    top: int = 6,
    frames: Iterable[Mapping[str, Any]] | None = None,
    root: Path | None = None,
    on_step: Callable[[str], None] = lambda _m: None,
    wait: Callable[[], None] = lambda: None,
    look: Look | None = None,
) -> tuple[Path | None, list[Highlight]]:
    """frames 는 경기 타임라인 (리플레이 녹화의 용·바론 표시용, 없어도 됨).

    look: 화면에서 체력바를 찾는 함수. 있으면 닉네임을 챔피언 이름으로 바꾼다.
    """
    kills, objectives, champions = read_moments(session_dir)
    if me not in champions:
        raise ValueError(f"'{me}' 이(가) 킬 기록에 없음. 가능한 챔피언: {', '.join(sorted(champions))}")  # fmt: skip
    if frames is not None:
        objectives = timeline_objectives(frames)
    line = SessionTimeline.load(session_dir)
    mine = sorted(k.time_ms for k in kills if k.killer == me)
    order = dict(zip(mine, effects.streaks(mine), strict=True))
    found = find_highlights(kills, objectives, me)
    # 내 처치가 있는 장면만 쓴다. 한 번도 없으면 도운 장면으로 만든다
    helped = not any(h.my_kills for h in found)
    picked, moments = [], []
    for h in best_last(pick_top([h for h in found if helped or h.my_kills], top)):
        moment = to_moment(h, line, order, helped=helped)
        if moment is not None:
            picked.append(h)
            moments.append(moment)
    if not moments:
        return None, []
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError("FFmpeg 를 찾지 못함")
    video = next(session_dir.glob("video.*"))
    home = root or artifact_root()
    out = home / OUT_DIR / session_dir.name
    letters = Letters(ffmpeg)
    song = None
    if songs := music.find_songs(home):
        on_step("노래의 박자를 찾는 중")
        # 같은 판은 다시 만들어도 같은 노래가 나오게 한다
        song = music.load_song(ffmpeg, songs[zlib.crc32(session_dir.name.encode()) % len(songs)])  # fmt: skip
    tags = None
    if look is not None:
        on_step("닉네임을 챔피언 이름으로 바꿀 준비를 하는 중")
        tags = learn_tags(session_dir, video, line, me, look, letters, ffmpeg, wait)
    result, used = effects.render(
        video,
        moments,
        out,
        ffmpeg,
        on_step,
        me=me,
        line="   ".join(f"{a} {b}" for a, b in game_stats(kills, me)),
        song=song,
        hands=Hands.load(session_dir, line, video),
        art=ChampionArt(home / ART_DIR),
        letters=letters,
        tags=tags,
        wait=wait,
    )
    picked = [picked[i] for i in used]
    rows = [
        {"file": f"clip_{i:02d}.mp4", "title": h.title, "start_game_ms": h.start_ms,
         "end_game_ms": h.end_ms, "score": h.score}
        for i, h in enumerate(picked, 1)
    ]  # fmt: skip
    data = {"session_id": session_dir.name, "champion": me, "share_allowed": False, "clips": rows,
            "music": song.title if song else None,
            "names": {"replaced": sum(bool(t.name) for t in tags.tags), "unknown": sum(not t.name for t in tags.tags)} if tags else None}  # fmt: skip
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
    out, items = build(session_dir, a.me, top=a.top, frames=frames, look=default_look())
    for h in items:
        print(f"{h.title} (점수 {h.score})")
    print(out or "하이라이트로 고를 장면이 없음")
    return 0 if out else 1


if __name__ == "__main__":
    raise SystemExit(main())

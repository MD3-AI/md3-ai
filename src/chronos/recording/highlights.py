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
import os
import subprocess
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from chronos.paths import artifact_root
from chronos.recording.ffmpeg_capture import find_ffmpeg
from chronos.recording.session_format import GAME_EVENTS_FILE, iter_jsonl
from chronos.recording.timeline import SessionTimeline

# 게임이 만든 영상 폴더 Highlights 와 겹치지 않는 이름 (Windows 는 대소문자를 구분하지 않음)
OUT_DIR = "highlight_clips"
MERGE_GAP_MS = 15_000
OBJECTIVE_GAP_MS = 20_000
BEFORE_MS, AFTER_MS = 8_000, 4_000
PEOPLE_MIN = 3
OBJECTIVES = {"DragonKill": "용", "BaronKill": "바론"}
TIMELINE_OBJECTIVES = {"DRAGON": "용", "BARON_NASHOR": "바론"}
FONTS = (
    "C:/Windows/Fonts/malgun.ttf",
    "/mnt/c/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
)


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


def _run(cmd: list[str], cwd: Path) -> None:
    # 관제에서 돌릴 때 검은 창을 띄우지 않고, 게임보다 낮은 순위로 돌린다 (Windows)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0
    )
    r = subprocess.run(
        cmd, cwd=cwd, capture_output=True, check=False, creationflags=flags
    )
    if r.returncode:
        tail = r.stderr.decode("utf-8", "replace")[-400:]
        raise RuntimeError(f"FFmpeg 실패: {tail}")


def make_video(
    video: Path,
    spans: list[tuple[int, int, str]],
    out_dir: Path,
    ffmpeg: str,
    on_step: Callable[[str], None] = lambda _m: None,
) -> Path:
    """(영상 시작 ms, 끝 ms, 자막) 목록 → 장면별 mp4 와 이어 붙인 highlights.mp4."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("clip_*.mp4"):  # 전에 만든 장면이 섞이지 않게
        old.unlink()
    font = next((f for f in FONTS if os.path.isfile(f)), None)
    names = []
    for i, (a, b, title) in enumerate(spans, 1):
        on_step(f"장면 {i}/{len(spans)} 자르는 중")
        name = f"clip_{i:02d}.mp4"
        vf = "fps=30,scale=1920:1080,format=yuv420p"
        if font:
            # 자막은 파일로 넘겨 특수문자 문제를 피한다
            (out_dir / "caption.txt").write_text(title, encoding="utf-8")
            path = font.replace(":", r"\:")
            vf += (f",drawtext=fontfile='{path}':textfile=caption.txt:fontsize=40:fontcolor=white:"
                   "box=1:boxcolor=black@0.55:boxborderw=14:x=(w-tw)/2:y=90:enable='lt(t,3.5)'")  # fmt: skip
        _run([ffmpeg, "-y", "-loglevel", "error", "-ss", f"{a / 1000:.3f}", "-i", str(video),
              "-t", f"{(b - a) / 1000:.3f}", "-an", "-vf", vf, "-c:v", "libx264",
              "-preset", "veryfast", "-crf", "20", name], out_dir)  # fmt: skip
        names.append(name)
    (out_dir / "caption.txt").unlink(missing_ok=True)
    listing = out_dir / "clips.txt"
    listing.write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")
    _run([ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-i", listing.name,
          "-c", "copy", "-movflags", "+faststart", "highlights.mp4"], out_dir)  # fmt: skip
    listing.unlink()
    return out_dir / "highlights.mp4"


def build(
    session_dir: Path,
    me: str,
    *,
    top: int = 6,
    frames: Iterable[Mapping[str, Any]] | None = None,
    root: Path | None = None,
    on_step: Callable[[str], None] = lambda _m: None,
) -> tuple[Path | None, list[Highlight]]:
    """frames 는 경기 타임라인 (리플레이 녹화의 용·바론 표시용, 없어도 됨)."""
    kills, objectives, champions = read_moments(session_dir)
    if me not in champions:
        raise ValueError(f"'{me}' 이(가) 킬 기록에 없음. 가능한 챔피언: {', '.join(sorted(champions))}")  # fmt: skip
    if frames is not None:
        objectives = timeline_objectives(frames)
    line = SessionTimeline.load(session_dir)
    picked, spans = [], []
    for h in pick_top(find_highlights(kills, objectives, me), top):
        a, b = line.video_ms(h.start_ms), line.video_ms(h.end_ms)
        if a is None:
            continue  # 영상에 없는 구간
        picked.append(h)
        spans.append((a, b if b is not None else a + h.end_ms - h.start_ms, h.title))
    if not spans:
        return None, []
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError("FFmpeg 를 찾지 못함")
    video = next(session_dir.glob("video.*"))
    out = (root or artifact_root()) / OUT_DIR / session_dir.name
    result = make_video(video, spans, out, ffmpeg, on_step)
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

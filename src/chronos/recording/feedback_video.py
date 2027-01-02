"""피드백 영상: 내가 죽은 장면을 판단 시점에 멈추고 다른 선택을 보여 준다 (Role A).

하이라이트와 달리 꾸미는 효과가 없다. 한 장면은 세 부분이다.
1. 죽기 전 상황을 그대로 (마우스가 지나간 길, 누른 키)
2. 판단 시점(죽기 4초 전)에 멈춤: 그때까지의 기록, 해 볼 수 있던 다른 선택과 장단점
3. 실제로 일어난 일: 판단 근거가 아니라 결과라고 적는다

조언은 death_scenes 가 공식 기록으로 만든 것을 그대로 옮긴다. 언어 모델은 쓰지 않는다.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from chronos.recording.canvas import (
    FPS,
    GOLD,
    MINT,
    RATE,
    RED,
    WHITE,
    ChampionArt,
    H,
    Hands,
    Letters,
    W,
    Writer,
    backdrop,
    join,
    paste,
    read_frames,
    read_sound,
    shade,
)
from chronos.recording.death_scenes import LOW_HP
from chronos.recording.effects import add_sound_at, hit, whoosh
from chronos.recording.ffmpeg_capture import find_ffmpeg
from chronos.recording.highlights import ART_DIR, OUT_DIR
from chronos.recording.timeline import SessionTimeline

FILE, INFO = "feedback.mp4", "feedback.json"
LEAD_MS, AFTER_MS = 6_000, 1_500
TITLE_S, HOLD_S, END_S = 2.4, 9.0, 7.0
SCENES = 5
KEYS = ("Q", "W", "E", "R", "D", "F")
PANEL = 690  # 멈춤 화면 오른쪽 설명 칸 너비
NAVY, GREY = (44, 27, 16), (190, 175, 160)
US, THEM = (255, 190, 90), (90, 90, 245)


def pick_deaths(deaths: Sequence[dict[str, Any]], top: int = SCENES) -> list[dict]:
    """조언할 근거가 많은 장면부터 고르고 시간 순으로 둔다. 근거가 없는 장면은 뺀다."""

    def weight(d: dict) -> tuple:
        hp = d["hp"] if d["hp"] is not None else 100
        return (-len(d["advice"]), hp, d["ms"])

    usable = [d for d in deaths if d["advice"]]
    return sorted(sorted(usable, key=weight)[:top], key=lambda d: d["ms"])


def clock(ms: float) -> str:
    s = int(ms // 1000)
    return f"{s // 60}:{s % 60:02d}"


def facts(death: dict[str, Any]) -> list[str]:
    """판단 시점까지의 공식 기록만 적는다."""
    hp, fallen = death["hp"], death["fallen_allies"]
    return [
        f"내 체력 {hp}% (직전 공식 기록)"
        if hp is not None
        else "내 체력은 기록이 없어 모름",
        f"직전에 먼저 쓰러진 아군: {', '.join(fallen)}"
        if fallen
        else "직전에 쓰러진 아군 없음",
    ]


class Painter:
    def __init__(self, letters: Letters, art: ChampionArt | None) -> None:
        self.letters, self.art = letters, art

    def text(self, f, x, y, text, size, color=WHITE, opacity=1.0, center=False) -> None:
        sprite = self.letters.make(text, size, color, edge=0)
        paste(f, sprite, x, y, opacity=opacity, center=center)

    def block(self, f, x, y, text, size, width, color=WHITE, opacity=1.0) -> int:
        """여러 줄. 다음 글자를 놓을 y 를 돌려준다."""
        for line in self.letters.lines(text, size, width):
            self.text(f, x, y, line, size, color, opacity)
            y += round(size * 1.42)
        return y

    def header(self, f, number: str, text: str, tag: str, color) -> None:
        label = self.letters.make(tag, 26, (30, 20, 12), edge=0)
        words = self.letters.make(f"{number}   {text}", 30, WHITE, edge=0)
        wide = label.size[0] + words.size[0] + 74
        shade(f, 40, 40, wide, 60, NAVY, 0.82)
        shade(f, 40, 40, label.size[0] + 28, 60, color, 1)
        paste(f, label, 52, 70 - label.size[1] / 2)
        paste(f, words, 52 + label.size[0] + 30, 70 - words.size[1] / 2)

    def keys(self, f, pressed: set[str]) -> None:
        for i, k in enumerate(KEYS):
            x, on = 40 + i * 62 + (14 if i > 3 else 0), k in pressed
            shade(f, x, H - 96, 54, 54, MINT if on else NAVY, 0.95 if on else 0.6)
            self.text(f, x + 27, H - 69, k, 28, (40, 30, 15) if on else GREY, 1, True)


def _title(p: Painter, me: str, count: int) -> Iterator[np.ndarray]:
    art = p.art.splash(me) if p.art else None
    base = cv2.GaussianBlur(art if art is not None else backdrop(), (0, 0), 18)
    base = cv2.convertScaleAbs(base, alpha=0.3)
    shade(base, 160, 440, 8, 210, MINT, 1)
    p.text(base, 200, 410, f"{me} 피드백", 84)
    p.text(base, 200, 545, f"죽은 장면 {count}개를 4초 전에 멈춰 봅니다", 40, GREY)
    p.text(base, 200, 610, "다른 선택의 결과는 확인할 수 없습니다", 30, GREY)
    for _ in range(round(TITLE_S * FPS)):
        yield base.copy()


def _boxes(f: np.ndarray, units: Sequence[dict[str, Any]], p: Painter) -> None:
    """모델이 화면에서 찾은 체력바. 잰 값이 아니라 추정이다."""
    for u in units:
        color = US if u["side"] == "us" else THEM
        x, y, w = u["x"] * W, u["y"] * H, max(60, u["width"] * W)
        a, b = (round(x - w / 2) - 8, round(y) - 16), (round(x + w / 2) + 8, round(y) + 16)  # fmt: skip
        cv2.rectangle(f, a, b, color, 3, cv2.LINE_AA)
        name = "나" if u["me"] else "아군" if u["side"] == "us" else "상대"
        if u["hp"] is not None:
            name += f" {round(100 * u['hp'])}%"
        label = p.letters.make(name, 24, color, edge=2)
        paste(f, label, a[0], a[1] - label.size[1] + 4)


def _pause(p: Painter, still: np.ndarray, death: dict, number: str, units) -> Iterator[np.ndarray]:  # fmt: skip
    """멈춘 화면과 설명. 설명은 위에서부터 차례로 나온다."""
    base = still.copy()
    _boxes(base, units, p)
    gray = cv2.cvtColor(cv2.cvtColor(base, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    base = cv2.addWeighted(base, 0.62, gray, 0.2, 0)
    x, wide = W - PANEL, PANEL - 90
    steps = []
    full = base.copy()
    shade(full, x, 0, PANEL, H, NAVY, 0.9)
    shade(full, x, 0, 6, H, MINT, 1)
    p.header(full, number, f"{clock(death['decision_ms'])} 판단 시점", "멈춤", MINT)
    y = 70
    p.text(full, x + 46, y, "이때까지의 기록", 30, MINT)
    y += 58
    for line in facts(death):
        y = p.block(full, x + 46, y, line, 34, wide) + 4
    if units:
        ours, theirs = (sum(u["side"] == s for u in units) for s in ("us", "them"))
        y = p.block(full, x + 46, y, f"화면에 보인 인원: 아군 {ours}, 상대 {theirs} (모델 추정)", 28, wide, GREY)  # fmt: skip
    steps.append(full.copy())
    y += 30
    p.text(full, x + 46, y, "다른 선택", 30, GOLD)
    y += 56
    for a in death["advice"][:2]:
        y = p.block(full, x + 46, y, a["do"], 38, wide) + 6
        for label, key, color in (("이럴 때", "when", GREY), ("장점", "pro", MINT), ("단점", "con", (120, 150, 250))):  # fmt: skip
            p.text(full, x + 46, y, label, 26, color)
            y = p.block(full, x + 150, y, a[key], 26, wide - 104) + 2
        y += 24
        steps.append(full.copy())
    p.text(full, x + 46, H - 62, "다른 선택의 결과는 확인할 수 없습니다", 24, GREY)
    steps[-1] = full
    total, each = round(HOLD_S * FPS), round(1.3 * FPS)
    for n in range(total):
        i = min(n // each, len(steps) - 1)
        before = steps[i - 1] if i else still
        k = min(1.0, (n - i * each) / 9)
        f = cv2.addWeighted(before, 1 - k, steps[i], k, 0) if k < 1 else steps[i].copy()
        shade(f, 0, H - 6, max(1, round(W * (n + 1) / total)), 6, MINT, 1)
        yield f


def _ending(p: Painter, review: dict[str, Any]) -> Iterator[np.ndarray]:
    base = cv2.convertScaleAbs(backdrop(), alpha=0.55)
    p.text(base, 160, 120, "이 판에서 되풀이된 점", 64)
    y = 270
    for row in review["patterns"][:3]:
        shade(base, 160, y, 6, 150, GOLD, 1)
        end = p.block(base, 200, y, row["text"], 38, W - 400)
        y = p.block(base, 200, end + 4, row["do"], 34, W - 400, MINT) + 54
    if not review["patterns"]:
        p.text(base, 160, 290, "세 번 이상 되풀이된 점은 없었습니다", 40, GREY)
    p.text(base, 160, H - 110, "한 판의 기록만 센 것입니다. 실력 점수가 아닙니다.", 28, GREY)  # fmt: skip
    for _ in range(round(END_S * FPS)):
        yield base.copy()


def calm_track(seconds: float) -> np.ndarray:
    """소리 없는 녹화에 까는 잔잔한 배경음. 낮은 화음과 느린 북만 쓴다."""
    out = np.zeros((int(seconds * RATE), 2), np.float32)
    chords = ((110, 165, 220), (87.3, 131, 220), (131, 165, 196), (98, 123.5, 147))
    step = 3.43  # 느린 북 네 번
    t = np.arange(int((step + 1.2) * RATE)) / RATE
    shape = np.minimum(1, np.minimum(t / 1.2, (t[-1] - t) / 1.2))
    pads = []
    for chord in chords:
        sides = [
            sum(
                np.sin(2 * np.pi * hz * k * t) + 0.3 * np.sin(4 * np.pi * hz * k * t)
                for hz in chord
            )
            for k in (0.998, 1.002)  # 좌우를 조금 다르게 해 넓게 들리게
        ]
        pads.append((np.stack(sides, axis=1) * shape[:, None] * 0.05).astype(np.float32))  # fmt: skip
    for i in range(int(seconds / step) + 1):
        add_sound_at(out, i * step, pads[i % 4])
        for k in range(4):
            add_sound_at(out, i * step + k * step / 4, hit(0) * 0.16)
    fade = min(len(out), 2 * RATE)
    out[-fade:] *= np.linspace(1, 0, fade)[:, None]
    return out


def make_sound(frames: int, heard, marks) -> np.ndarray:
    """게임 소리가 있으면 그것만, 없으면 배경음에 장면이 바뀌는 소리를 얹는다."""
    if heard:
        track = np.zeros((frames * RATE // FPS, 2), np.float32)
        for at, sound in heard:
            add_sound_at(track, at / FPS, sound)
        return track
    track = calm_track(frames / FPS)
    for at, kind in marks:
        sound = whoosh() * 0.5 if kind == "상황" else hit(1) * (0.5 if kind == "멈춤" else 0.8)  # fmt: skip
        add_sound_at(track, at / FPS, sound)
    return np.tanh(track)


def render(
    video: Path,
    review: dict[str, Any],
    line: SessionTimeline,
    out_dir: Path,
    ffmpeg: str,
    on_step: Callable[[str], None] = lambda _m: None,
    *,
    hands: Hands | None = None,
    art: ChampionArt | None = None,
    look: Callable[[int], Sequence[dict[str, Any]]] = lambda _ms: (),
    wait: Callable[[], None] = lambda: None,
) -> Path | None:
    """look: 멈춘 영상 시각 → 화면에서 찾은 체력바 (모델이 없으면 빈 목록)."""
    scenes = []
    for d in pick_deaths(review["deaths"]):
        stop, end = line.video_ms(d["decision_ms"]), line.video_ms(d["ms"])
        if stop is not None and end is not None:
            scenes.append((d, stop, end))
    if not scenes:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    p, me = Painter(Letters(ffmpeg), art), review["champion"]
    sounds: list[tuple[int, np.ndarray]] = []
    marks: list[tuple[int, str]] = []
    raw, frames = out_dir / "feedback_raw.mp4", 0

    def scene(d, stop: int, end: int, number: str) -> Iterator[np.ndarray]:
        start = max(0, stop - LEAD_MS)
        spans = ((start, stop, "상황", GOLD), (stop, end + AFTER_MS, "실제 결과", RED))
        units = look(stop)
        for a, b, tag, color in spans:
            heard = read_sound(ffmpeg, video, a, b - a)
            if heard is not None:
                sounds.append((w.frames, heard))
            if tag == "상황":
                marks.append((w.frames, tag))
            f, dead = None, False
            for n, f in enumerate(read_frames(ffmpeg, video, a, b - a)):
                t = a + n * 1000 / FPS
                if hands:
                    hands.draw(f, t, tail=800)
                    p.keys(f, hands.pressed(t))
                if tag == "상황":
                    text = f"{clock(d['decision_ms'])} 까지 {max(0, stop - t) / 1000:.0f}초"  # fmt: skip
                elif t < end:
                    text = "판단 뒤에 일어난 일"
                else:
                    if not dead:
                        marks.append((w.frames, tag))
                        dead = True
                    helped = f" (도운 상대 {d['helpers']}명)" if d["helpers"] else ""
                    text = f"{d['killer'] or '상대'}에게 죽음{helped}"
                p.header(f, number, text, tag, color)
                yield f
            if tag == "상황" and f is not None:
                marks.append((w.frames, "멈춤"))
                still = next(read_frames(ffmpeg, video, stop, 200), None)
                yield from _pause(p, f if still is None else still, d, number, units)

    try:
        with Writer(ffmpeg, raw) as w:

            def write(pictures: Iterator[np.ndarray]) -> None:
                for f in pictures:
                    if w.frames % 15 == 0:
                        wait()
                    w.write(f)

            write(_title(p, me, len(scenes)))
            for i, (d, stop, end) in enumerate(scenes, 1):
                on_step(f"피드백 장면 {i}/{len(scenes)} 만드는 중")
                write(scene(d, stop, end, f"{i} / {len(scenes)}"))
            write(_ending(p, review))
            frames = w.frames
        track = make_sound(frames, sounds, marks)
        join(ffmpeg, [raw], track, out_dir / FILE)
    finally:
        raw.unlink(missing_ok=True)
    return out_dir / FILE


def build(
    session_dir: Path, review: dict[str, Any], root: Path, **options: Any
) -> Path | None:
    """저장된 녹화 하나의 피드백 영상. 보여 줄 장면이 없으면 None."""
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError("FFmpeg 를 찾지 못함")
    video = next(session_dir.glob("video.*"))
    line = SessionTimeline.load(session_dir)
    out_dir = root / OUT_DIR / session_dir.name
    made = render(
        video,
        review,
        line,
        out_dir,
        ffmpeg,
        hands=Hands.load(session_dir, line, video),
        art=ChampionArt(root / ART_DIR),
        **options,
    )
    if made is None:
        return None
    low = sum(d["hp"] is not None and d["hp"] <= LOW_HP for d in review["deaths"])
    info = {
        "session_id": session_dir.name,
        "champion": review["champion"],
        "share_allowed": False,
        "scenes": len(pick_deaths(review["deaths"])),
        "deaths": len(review["deaths"]),
        "low_hp_deaths": low,
    }
    (out_dir / INFO).write_text(
        json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return made

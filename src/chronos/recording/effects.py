"""하이라이트 편집 (Role A): 노래 박자에 맞춰 내 처치만 잇는다.

- 처치는 모두 박 위에 떨어지고, 가장 잘한 장면의 첫 처치는 노래가 터지는 순간에 온다.
- 처치 둘레만 느려지고 사이는 조금 빠르게 흐른다. 장면은 박에 맞춰 바로 자른다.
- 꾸밈은 짧은 확대와 마우스 자국뿐이다. 글자는 트리플킬부터만 띄운다.

노래가 없으면 일정한 박자로만 자르고 반주를 지어내지 않는다.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np

from chronos.recording.canvas import (
    RATE,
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
)
from chronos.recording.music import Song
from chronos.recording.nametags import NameTags, cover_chat

FPS = 60
STREAK_MS = 10_000  # 이 안에 이어서 잡으면 연속 킬 (게임 표시와 같은 기준)
WORDS = ("처치", "더블킬", "트리플킬", "쿼드라킬", "펜타킬")
BIG = {3: "TRIPLE KILL", 4: "QUADRA KILL", 5: "PENTA KILL"}
PLAIN_BEAT_S = 0.5  # 노래가 없을 때의 박
INTRO_BEATS, END_BEATS = 6, 6
LEAD, LEAD_BEST, LEAD_AGAIN, TAIL = 6, 8, 4, 2  # 처치 앞뒤로 보여 줄 박
TAIL_BIG = 4  # 큰 글자가 뜨는 처치 뒤. 글자가 다음 장면으로 넘어가지 않게 길게 둔다
JOIN_MS = 4_500  # 처치 사이가 이보다 짧으면 자르지 않고 잇는다
FAST, DIP, WIDE_S = 1.2, 0.78, 0.26  # 평소 빠르기, 처치 때 느려지는 정도와 폭
LONGEST_S = 60  # 시작과 끝 화면까지 더한 전체 길이


@dataclass(frozen=True)
class Kill:
    at_ms: int  # 영상 시각
    victim: str
    streak: int = 1


@dataclass(frozen=True)
class Moment:
    kills: tuple[Kill, ...]


@dataclass(frozen=True)
class Cut:
    """끊지 않고 이어지는 한 토막. source 는 만든 화면마다 영상의 몇 ms 인지."""

    moment: int
    first: int  # 전체에서 몇 번째 화면부터인지
    source: np.ndarray


@dataclass(frozen=True)
class Edit:
    beat_s: float
    cuts: tuple[Cut, ...]
    hits: tuple[tuple[int, Kill], ...]  # (화면 번호, 처치)
    spans: tuple[tuple[int, int, int], ...]  # (장면 번호, 시작 화면, 끝 화면)
    frames: int
    drop_frame: int  # 노래가 터져야 하는 화면


def streaks(kills_ms: Sequence[int]) -> list[int]:
    """처치 시각 → 몇 연속째인지. 간격이 길면 처음부터 다시 센다. 펜타킬이 끝이다."""
    out: list[int] = []
    n, last = 0, None
    for t in sorted(kills_ms):
        n = n + 1 if last is not None and t - last <= STREAK_MS else 1
        out.append(min(n, len(WORDS)))
        last = t
    return out


# ------------------------------------------------------------------ 박자에 맞추기
def _speed(away_s: np.ndarray) -> np.ndarray:
    return FAST - DIP * np.exp(-((away_s / WIDE_S) ** 2))


def _source(kills: Sequence[int], beats: Sequence[int], frames: np.ndarray, beat_s: float):  # fmt: skip
    """처치 kills(ms)가 beats 번째 박에 오도록 화면마다 영상 시각을 정한다."""
    at = np.array(beats) * beat_s
    t = frames / FPS
    fine = np.arange(t[0] - 1e-9, t[-1] + 0.01, 0.002)
    away = np.abs(fine[:, None] - at[None]).min(axis=1)
    run = np.concatenate([[0], np.cumsum(_speed(away[:-1]) * 0.002)]) * 1000
    marks = np.interp(at, fine, run)
    # 처치 사이는 두 처치가 모두 제 박에 오도록 빠르기를 고르게 늘이거나 줄인다
    place = run - marks[0] + kills[0]
    for i in range(len(kills) - 1):
        inside = (run > marks[i]) & (run <= marks[i + 1])
        k = (kills[i + 1] - kills[i]) / (marks[i + 1] - marks[i])
        place[inside] = kills[i] + (run[inside] - marks[i]) * k
    after = run > marks[-1]
    place[after] = kills[-1] + run[after] - marks[-1]
    return np.maximum(0, np.interp(t, fine, place))


def _runs(kills: Sequence[Kill]) -> list[list[Kill]]:
    out: list[list[Kill]] = []
    for k in kills:
        if out and k.at_ms - out[-1][-1].at_ms <= JOIN_MS:
            out[-1].append(k)
        else:
            out.append([k])
    return out


def arrange(moments: Sequence[Moment], beat_s: float, room_s: float = math.inf) -> Edit:
    """장면들을 박 위에 늘어놓는다. 맨 끝 장면의 첫 처치가 노래가 터지는 곳이다.

    room_s: 노래가 터지기 전까지의 길이. 넘치면 덜 중요한 앞 장면부터 뺀다.
    """
    moments = list(moments)
    while True:
        edit = _arrange(moments, beat_s)
        over = edit.drop_frame / FPS > room_s or edit.frames / FPS > LONGEST_S
        if not over:
            return edit
        if len(moments) == 1:
            # 한 장면만으로도 길면 앞쪽 처치부터 뺀다
            if len(moments[0].kills) == 1 or edit.frames / FPS <= LONGEST_S:
                return edit
            moments[0] = Moment(moments[0].kills[1:])
            continue
        weakest = min(range(len(moments) - 1), key=lambda i: len(moments[i].kills))
        moments.pop(weakest)


def _arrange(moments: Sequence[Moment], beat_s: float) -> Edit:
    def frame(beat: int) -> int:
        return round(beat * beat_s * FPS)

    now, cuts, hits, spans, top = INTRO_BEATS, [], [], [], 0
    for m, moment in enumerate(moments):
        last, began = m == len(moments) - 1, now
        runs = _runs(moment.kills)
        for r, kills in enumerate(runs):
            lead = LEAD_AGAIN if r else LEAD_BEST if last else LEAD
            places = [now + lead]
            for a, b in pairwise(kills):
                gap = (b.at_ms - a.at_ms) / 1000
                places.append(places[-1] + max(1, round(gap / beat_s / 1.05)))
            end = places[-1] + (END_BEATS if last and r == len(runs) - 1 else TAIL_BIG if kills[-1].streak in BIG else TAIL)  # fmt: skip
            frames = np.arange(frame(now), frame(end))
            source = _source([k.at_ms for k in kills], places, frames, beat_s)
            cuts.append(Cut(m, frame(now), source))
            hits += [(frame(p), k) for p, k in zip(places, kills, strict=True)]
            if last and not r:
                top = frame(places[0])
            now = end
        spans.append((m, frame(began), frame(now)))
    return Edit(beat_s, tuple(cuts), tuple(hits), tuple(spans), frame(now), top)


# ------------------------------------------------------------------ 화면
def _ease(k: float) -> float:
    k = min(1.0, max(0.0, k))
    return 1 - (1 - k) ** 3


class Look:
    """한 번 만들어 두고 계속 쓰는 색감."""

    def __init__(self) -> None:
        y, x = np.mgrid[-1 : 1 : H * 1j, -1 : 1 : W * 1j].astype(np.float32)
        k = 1 - 0.3 * np.clip(np.sqrt(x * x + y * y) - 0.6, 0, 1) ** 1.4
        self.vignette = cv2.merge([(k * 255).astype(np.uint8)] * 3)
        x = np.arange(256, dtype=np.float32) / 255
        curve = x**0.95 + 0.025 * np.sin((x - 0.5) * 2 * math.pi)
        lut = np.clip(np.stack([curve + 0.012 * (1 - x), curve, curve + 0.014 * x], axis=1), 0, 1)  # fmt: skip
        self.lut = (lut * 255).astype(np.uint8).reshape(256, 1, 3)

    def grade(self, frame: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        frame = cv2.addWeighted(frame, 1.1, gray, -0.1, 0)
        return cv2.multiply(cv2.LUT(frame, self.lut), self.vignette, scale=1 / 255)


def camera(frame: np.ndarray, zoom: float, cx: float = W / 2, cy: float = H / 2):
    if zoom <= 1.001:
        return frame
    x = min(max(cx - W / zoom / 2, 0), W - W / zoom)
    y = min(max(cy - H / zoom / 2, 0), H - H / zoom)
    m = np.float32([[zoom, 0, -x * zoom], [0, zoom, -y * zoom]])
    return cv2.warpAffine(frame, m, (W, H), flags=cv2.INTER_LINEAR)


def _big_word(frame, letters: Letters, text: str, s: float) -> None:
    """자간이 조금씩 벌어지며 나타났다 사라지는 글자."""
    if not 0 <= s < 1.5:
        return
    k, out = _ease(s / 0.25), 1 - _ease((s - 1.1) / 0.4)
    glyphs = [letters.make(c, 62, WHITE, edge=1, latin=True) if c != " " else None for c in text]  # fmt: skip
    gap = 9 + 7 * k + 3 * s
    wide = sum((g.size[0] if g else 24) + gap for g in glyphs) - gap
    x = W / 2 - wide / 2
    for g in glyphs:
        if g:
            paste(frame, g, x, H * 0.3 - g.size[1] / 2, opacity=k * out)
        x += (g.size[0] if g else 24) + gap


def _intro(letters: Letters, cover: np.ndarray, me: str, line: str, total: int):
    dark = np.linspace(0.25, 1, W, dtype=np.float32)
    shade = cv2.merge([np.tile((dark * 255).astype(np.uint8), (H, 1))] * 3)
    cover = cv2.multiply(cover, shade, scale=1 / 255)
    name = letters.make(me, 118, WHITE, edge=0)
    small = letters.make(line, 32, (205, 210, 215), edge=0)
    for n in range(total):
        s = n / FPS
        f = camera(cover, 1.03 + 0.03 * s).copy()
        for sprite, at, y in ((name, 0.2, 800), (small, 0.45, 950)):
            k = _ease((s - at) / 0.5)
            paste(f, sprite, 120 - 24 * (1 - k), y - sprite.size[1] / 2, opacity=k)
        light = min(1.0, s / 0.35)
        yield cv2.convertScaleAbs(f, alpha=light) if light < 1 else f


def _footage(
    ffmpeg: str, video: Path, cut: Cut, hands: Hands | None, tags: NameTags | None
):
    """토막 하나의 원본 화면. 느린 곳은 앞뒤 화면을 섞어 부드럽게 한다."""
    a, b = float(cut.source[0]), float(cut.source[-1])

    def raw():
        return read_frames(ffmpeg, video, a, b - a + 250, FPS)

    def ready():
        tracks = tags.read(raw()) if tags else []
        for n, f in enumerate(raw()):
            if tags:
                tags.cover(f, [u for t in tracks if (u := t.at(n))])
                cover_chat(f)
            yield f

    source, at = ready(), 0
    try:
        now = next(source, None)
        if now is None:
            now = np.zeros((H, W, 3), np.uint8)
        after = next(source, now)
        for ms in cut.source:
            where = (ms - a) * FPS / 1000
            while at + 1 <= where:
                at, now, after = at + 1, after, next(source, after)
            k = where - at
            slow = 0.15 < k < 0.85
            f = cv2.addWeighted(now, 1 - k, after, k, 0) if slow else (after if k >= 0.85 else now).copy()  # fmt: skip
            if hands:
                if tags and "TAB" in hands.pressed(ms):  # 점수판에는 닉네임이 다 나온다
                    box = f[H // 10 : H * 3 // 4, W // 6 : W * 5 // 6]
                    box[:] = cv2.blur(cv2.blur(box, (61, 61)), (61, 61))
                hands.draw(f, ms, tail=260, strength=0.75)
            yield f
    finally:
        source.close()


def _pictures(edit: Edit, footage, look: Look, letters: Letters, hands: Hands | None, song: Song | None):  # fmt: skip
    """토막들을 순서대로 그린다. (화면 번호, 화면)"""
    beat = edit.beat_s * FPS
    credit = letters.make(f"Music: {song.title}", 24, (190, 195, 200), edge=0) if song else None  # fmt: skip
    for cut in edit.cuts:
        for i, f in enumerate(footage(cut)):
            n = cut.first + i
            zoom, cx, cy = 1 + 0.05 * math.exp(-i / 7), W / 2, H / 2
            light = 1.0
            for at, kill in edit.hits:
                s = (n - at) / FPS
                if -0.05 <= s < 0.9:
                    k = math.exp(-5.5 * s) if s >= 0 else (s + 0.05) / 0.05
                    zoom += 0.075 * k
                    light += 0.16 * math.exp(-14 * max(0, s))
                    spot = hands.at(kill.at_ms) if hands else None
                    if spot:  # 마우스가 있던 곳이 싸운 곳에 가깝다
                        cx, cy = (W / 2 + spot[0]) / 2, (H / 2 + spot[1]) / 2
            if song and n >= edit.drop_frame:  # 노래가 터진 뒤에는 박마다 살짝 숨 쉰다
                zoom += 0.012 * math.exp(-((n - edit.drop_frame) % beat) / 6)
            f = look.grade(camera(f, zoom, cx, cy))
            left = edit.frames - n
            light *= min(1.0, left / (2.5 * beat))
            if abs(light - 1) > 0.01:
                f = cv2.convertScaleAbs(f, alpha=light)
            # 이 토막에서 가장 최근의 큰 기록만 띄운다
            big = [
                (at, k)
                for at, k in edit.hits
                if cut.first <= at <= n and k.streak in BIG
            ]
            if big:
                _big_word(f, letters, BIG[big[-1][1].streak], (n - big[-1][0]) / FPS)
            if credit and left < 4 * beat:
                k = min(1.0, (4 * beat - left) / 20, left / 20)
                paste(f, credit, W - credit.size[0] - 48, H - 70, opacity=0.9 * k)
            yield n, f


# ------------------------------------------------------------------ 소리
def _noise(n: int, low: float, high: float, seed: int) -> np.ndarray:
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    hz = np.fft.rfftfreq(n, 1 / RATE)
    middle = np.log2(np.maximum(hz, 1) / math.sqrt(low * high)) / math.log2(high / low)
    out = np.fft.irfft(spectrum * np.exp(-(middle**2) * 4), n)
    return (out / (np.abs(out).max() + 1e-9)).astype(np.float32)


def whoosh() -> np.ndarray:
    n = int(RATE * 0.5)
    t = np.arange(n) / RATE
    return _noise(n, 500, 5000, 1) * np.exp(-(((t - 0.22) / 0.1) ** 2)) * 0.45


def hit(big: float) -> np.ndarray:
    """낮게 쿵 하는 소리. 높은 음은 쓰지 않는다."""
    n = int(RATE * 0.9)
    t = np.arange(n) / RATE
    boom = np.sin(2 * math.pi * (46 * t + 5.5 * (1 - np.exp(-18 * t)))) * np.exp(-5 * t)
    snap = _noise(n, 300, 3500, 2) * np.exp(-38 * t)
    return ((0.75 * boom + 0.4 * snap) * min(1.0, 0.55 + 0.15 * big)).astype(np.float32)


def add_sound_at(track: np.ndarray, at_s: float, sound: np.ndarray) -> None:
    a = max(0, round(at_s * RATE))
    sound = sound[: max(0, len(track) - a)]
    track[a : a + len(sound)] += sound[:, None] if sound.ndim == 1 else sound


def _game_sound(ffmpeg: str, video: Path, cut: Cut) -> np.ndarray | None:
    """게임 소리를 화면과 같은 빠르기로 늘이고 줄인다."""
    a, b = float(cut.source[0]), float(cut.source[-1])
    raw = read_sound(ffmpeg, video, a, b - a + 250)
    if raw is None:
        return None
    n = len(cut.source)
    at = np.interp(np.arange(n * RATE // FPS) * FPS / RATE, np.arange(n), cut.source - a)  # fmt: skip
    grid, at = np.arange(len(raw)), at * RATE / 1000
    out = np.stack([np.interp(at, grid, raw[:, c], right=0) for c in (0, 1)], axis=1)
    edge = min(RATE // 100, len(out) // 2)  # 자른 자리에서 튀는 소리를 막는다
    out[:edge] *= np.linspace(0, 1, edge)[:, None]
    out[-edge:] *= np.linspace(1, 0, edge)[:, None]
    return out.astype(np.float32)


def mix(edit: Edit, song: Song | None, game: Sequence[np.ndarray | None]) -> np.ndarray:
    track = np.zeros((edit.frames * RATE // FPS, 2), np.float32)
    if song:
        a = round((song.drop_s - edit.drop_frame / FPS) * RATE)
        piece = song.sound[max(0, a) : max(0, a) + len(track)] * 0.8
        add_sound_at(track, max(0, -a) / RATE, piece)
    for cut, sound in zip(edit.cuts, game, strict=True):
        if sound is not None:
            add_sound_at(track, cut.first / FPS, sound * (0.6 if song else 1.0))
    for at, kill in edit.hits:
        add_sound_at(track, at / FPS, hit(kill.streak) * 0.3)
    rise, fall = RATE // 3, min(len(track), round(5 * edit.beat_s * RATE))
    track[:rise] *= np.linspace(0, 1, rise)[:, None]
    track[-fall:] *= np.linspace(1, 0, fall)[:, None] ** 1.5
    return np.tanh(track * 1.05) * 0.93


# ------------------------------------------------------------------ 만들기
def render(
    video: Path,
    moments: Sequence[Moment],
    out_dir: Path,
    ffmpeg: str,
    on_step: Callable[[str], None] = lambda _m: None,
    *,
    me: str = "",
    line: str = "",
    song: Song | None = None,
    hands: Hands | None = None,
    art: ChampionArt | None = None,
    letters: Letters | None = None,
    tags: NameTags | None = None,
    wait: Callable[[], None] = lambda: None,
) -> tuple[Path, list[int]]:
    """highlights.mp4 와 장면별 clip_01.mp4 … 를 만든다. (영상, 실제로 쓴 장면 번호)

    wait: 이따금 부른다. 게임이 시작되면 끝날 때까지 여기서 멈춰 게임을 방해하지 않는다.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in (*out_dir.glob("clip_*.mp4"), *out_dir.glob("raw_*.mp4")):
        old.unlink()  # 전에 만든 장면이 섞이지 않게
    letters = letters or Letters(ffmpeg)
    beat_s = song.beat_s if song else PLAIN_BEAT_S
    edit = arrange(moments, beat_s, song.drop_s if song else math.inf)
    used = [moments.index(m) for m in _kept(moments, edit)]
    cover = art.splash(me) if art else None
    cover = backdrop() if cover is None else cover
    look, raws = Look(), []

    def write(name: str, pictures: Iterable[np.ndarray]) -> None:
        raws.append(out_dir / name)
        with Writer(ffmpeg, raws[-1], FPS) as w:
            for f in pictures:
                if w.frames % 20 == 0:
                    wait()
                w.write(f)

    try:
        on_step("시작 화면 만드는 중")
        write("raw_00.mp4", _intro(letters, cover, me, line, edit.spans[0][1]))
        drawn = _pictures(edit, lambda c: _footage(ffmpeg, video, c, hands, tags), look, letters, hands, song)  # fmt: skip
        for i, (_, start, end) in enumerate(edit.spans, 1):
            on_step(f"장면 {i}/{len(edit.spans)} 편집하는 중")
            write(f"raw_{i:02d}.mp4", (next(drawn)[1] for _ in range(end - start)))
        on_step("노래를 넣고 이어 붙이는 중")
        track = mix(edit, song, [_game_sound(ffmpeg, video, c) for c in edit.cuts])
        for i, (_, start, end) in enumerate(edit.spans, 1):
            piece = track[start * RATE // FPS : end * RATE // FPS]
            join(ffmpeg, [raws[i]], piece, out_dir / f"clip_{i:02d}.mp4")
        join(ffmpeg, raws, track, out_dir / "highlights.mp4")
    finally:
        for raw in out_dir.glob("raw_*.mp4"):
            raw.unlink(missing_ok=True)
    return out_dir / "highlights.mp4", used


def _kept(moments: Sequence[Moment], edit: Edit) -> list[Moment]:
    """길이 때문에 빠진 장면을 뺀 나머지."""
    shown = {k for _, k in edit.hits}
    return [m for m in moments if m.kills[-1] in shown]

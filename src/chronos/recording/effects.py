"""하이라이트 영상 꾸미기 (Role A).

- 시작 화면: 챔피언 그림, 이름, 그 판의 처치·도움
- 처치 순간: 확대·흔들림·번쩍임·퍼지는 고리·불꽃, 처치 카드, "더블킬" 글자, 마지막 처치는 느리게
- 마우스가 지나간 길과 클릭한 자리
- 장면 사이는 휙 넘기고, 가장 잘한 장면을 맨 끝에 둔다

녹화에 게임 소리가 있으면 그 소리에 효과음만 얹는다. 소리 없는 예전 녹화에는 합성한 반주를 깐다.
음원 파일은 쓰지 않는다.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from chronos.recording.canvas import (
    BLUE,
    FPS,
    GOLD,
    RATE,
    RED,
    WHITE,
    ChampionArt,
    H,
    Hands,
    Letters,
    Sprite,
    W,
    Writer,
    add_light,
    backdrop,
    join,
    paste,
    read_frames,
    read_sound,
    shade,
)

SOURCE_FPS = 60  # 느리게 틀 때 끊기지 않게 원본은 촘촘히 읽는다
SLOW = 0.35
SLOW_BEFORE, SLOW_AFTER, SLOW_EASE = 250, 420, 180  # 마지막 처치 둘레 (영상 ms)
INTRO, OUTRO = 2.6, 2.8
STREAK_MS = 10_000  # 이 안에 이어서 잡으면 연속 킬 (게임 표시와 같은 기준)
WORDS = ("처치", "더블킬", "트리플킬", "쿼드라킬", "펜타킬")
# 연속 킬이 이어질수록 센 색 (위쪽 색, 아래쪽 색, 빛)
TIERS = (
    ((250, 250, 250), (150, 210, 245), (120, 90, 40)),
    ((255, 245, 215), (255, 165, 50), (230, 110, 20)),
    ((255, 215, 250), (245, 85, 190), (190, 30, 130)),
    ((215, 230, 255), (60, 70, 250), (30, 20, 200)),
    ((225, 255, 255), (40, 190, 255), (10, 110, 235)),
)


@dataclass(frozen=True)
class Kill:
    at_ms: int  # 영상 시각
    killer: str
    victim: str
    mine: bool  # 내 처치. 아니면 내가 도운 처치


@dataclass(frozen=True)
class Scene:
    parts: tuple[tuple[int, int], ...]  # 보여 줄 영상 구간들 (ms)
    title: str
    kills: tuple[Kill, ...] = ()
    best: bool = False


@dataclass(frozen=True)
class Beat:
    frame: int  # 만든 장면의 몇 번째 화면
    kill: Kill
    streak: int  # 0 이면 도움

    @property
    def word(self) -> str:
        return WORDS[self.streak - 1] if self.streak else "도움"


def streaks(kills_ms: Sequence[int]) -> list[int]:
    """처치 시각 → 몇 연속째인지. 간격이 길면 처음부터 다시 센다. 펜타킬이 끝이다."""
    out: list[int] = []
    n, last = 0, None
    for t in sorted(kills_ms):
        n = n + 1 if last is not None and t - last <= STREAK_MS else 1
        out.append(min(n, len(WORDS)))
        last = t
    return out


def plan(scene: Scene) -> tuple[list[tuple[int, float]], list[Beat]]:
    """(만든 화면마다 몇 번째 구간의 어느 영상 시각인지, 처치가 나오는 화면들)."""
    mine = [k.at_ms for k in scene.kills if k.mine]
    slow_at = mine[-1] if mine else None
    shots: list[tuple[int, float]] = []
    for i, (a, b) in enumerate(scene.parts):
        t = float(a)
        while t < b:
            shots.append((i, t))
            speed = 1.0
            if slow_at is not None and slow_at - a > 600 and b - slow_at > 600:
                away = max(slow_at - SLOW_BEFORE - t, t - slow_at - SLOW_AFTER, 0)
                speed = SLOW + (1 - SLOW) * min(1.0, away / SLOW_EASE)
            t += 1000 / FPS * speed
    order = dict(zip(sorted(mine), streaks(mine), strict=True))
    beats = []
    for k in sorted(scene.kills, key=lambda k: k.at_ms):
        part = next((i for i, (a, b) in enumerate(scene.parts) if a <= k.at_ms < b), None)  # fmt: skip
        if part is None:
            continue
        frame = next((n for n, (i, t) in enumerate(shots) if i == part and t >= k.at_ms), None)  # fmt: skip
        if frame is not None:
            beats.append(Beat(frame, k, order[k.at_ms] if k.mine else 0))
    return shots, beats


# ------------------------------------------------------------------ 화면
def _ease(k: float) -> float:
    k = min(1.0, max(0.0, k))
    return 1 - (1 - k) ** 3


def _vignette() -> np.ndarray:
    y, x = np.mgrid[-1 : 1 : H * 1j, -1 : 1 : W * 1j].astype(np.float32)
    k = 1 - 0.3 * np.clip(np.sqrt(x * x + y * y) - 0.55, 0, 1) ** 1.4
    return cv2.merge([(k * 255).astype(np.uint8)] * 3)


def _rays() -> np.ndarray:
    """가운데로 몰리는 빛줄기."""
    rng = np.random.default_rng(7)
    out = np.zeros((H, W, 3), np.uint8)
    for a in rng.uniform(0, 2 * math.pi, 90):
        r0, half = rng.uniform(620, 860), rng.uniform(0.002, 0.009)
        far = 1400
        tri = np.array(
            [
                [W / 2 + r0 * math.cos(a), H / 2 + r0 * 0.62 * math.sin(a)],
                [W / 2 + far * math.cos(a - half), H / 2 + far * math.sin(a - half)],
                [W / 2 + far * math.cos(a + half), H / 2 + far * math.sin(a + half)],
            ]
        )
        cv2.fillConvexPoly(out, tri.astype(np.int32), (190, 215, 235), cv2.LINE_AA)
    return cv2.GaussianBlur(out, (0, 0), 2)


class Look:
    """한 번 만들어 두고 계속 쓰는 그림들."""

    def __init__(self, letters: Letters, art: ChampionArt | None):
        self.letters, self.art = letters, art
        self.vignette, self.rays = _vignette(), _rays()
        x = np.arange(256, dtype=np.float32) / 255
        curve = x**0.93 + 0.03 * np.sin((x - 0.5) * 2 * math.pi)
        # 어두운 곳은 살짝 푸르게, 밝은 곳은 살짝 따뜻하게
        lut = [curve + 0.018 * (1 - x), curve, curve + 0.022 * x]
        lut = np.clip(np.stack(lut, axis=1), 0, 1) * 255
        self.lut = lut.astype(np.uint8).reshape(256, 1, 3)
        self._icons: dict[tuple, Sprite | None] = {}

    def icon(self, name: str, size: int, ring) -> Sprite | None:
        key = (name, size, ring)
        if key not in self._icons:
            self._icons[key] = self.art.icon(name, size, ring) if self.art else None
        return self._icons[key]

    def grade(self, frame: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        frame = cv2.addWeighted(frame, 1.16, gray, -0.16, 0)
        return cv2.multiply(cv2.LUT(frame, self.lut), self.vignette, scale=1 / 255)


def _camera(frame: np.ndarray, zoom: float, cx: float, cy: float, dx: float, dy: float):
    if zoom <= 1.001 and abs(dx) + abs(dy) < 0.5:
        return frame
    zoom = max(
        zoom, 1 + 2 * max(abs(dx) / W, abs(dy) / H)
    )  # 흔들려도 가장자리가 안 비게
    x = min(max(cx - W / zoom / 2 + dx, 0), W - W / zoom)
    y = min(max(cy - H / zoom / 2 + dy, 0), H - H / zoom)
    m = np.float32([[zoom, 0, -x * zoom], [0, zoom, -y * zoom]])
    return cv2.warpAffine(frame, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)  # fmt: skip


def _burst(frame: np.ndarray, x: float, y: float, s: float, color, seed: int, big: float):  # fmt: skip
    """퍼지는 고리와 튀는 불꽃."""
    if s > 0.9:
        return
    k = _ease(s / 0.55)
    light = np.zeros((H // 2, W // 2, 3), np.uint8)
    fade = max(0.0, 1 - s / 0.55)
    c = (int(x / 2), int(y / 2))
    if fade > 0:
        for r, width in ((230 * big, 9), (150 * big, 4)):
            cv2.circle(light, c, int(12 + r * k), [v * fade for v in color], max(1, int(width * fade)), cv2.LINE_AA)  # fmt: skip
    rng = np.random.default_rng(seed)
    n = int(46 * big)
    angle, speed = rng.uniform(0, 2 * math.pi, n), rng.uniform(120, 620, n) * big
    life = rng.uniform(0.35, 0.9, n)
    for a, v, L in zip(angle, speed, life, strict=True):
        if s >= L:
            continue
        g = 1 - s / L

        def at(u: float, a=a, v=v) -> tuple[int, int]:
            d = v * (1 - math.exp(-3.2 * u)) / 3.2 * 1.6
            return int(c[0] + d * math.cos(a)), int(c[1] + d * math.sin(a) + 160 * u * u)  # fmt: skip

        cv2.line(light, at(max(0, s - 0.035)), at(s), [v2 * g for v2 in (150, 225, 255)], 2, cv2.LINE_AA)  # fmt: skip
    light = cv2.add(light, cv2.GaussianBlur(light, (0, 0), 7))
    add_light(frame, cv2.resize(light, (W, H)))


def _card(frame, look: Look, beat: Beat, s: float, row: int) -> None:
    """왼쪽 위에 쌓이는 처치 카드: 처치한 챔피언 → 쓰러진 챔피언."""
    if not 0 <= s < 3.4:
        return
    k = _ease(s / 0.28)
    out = 1 - min(1.0, max(0.0, (s - 3.0) / 0.4))
    x, y, tall = int(56 - 560 * (1 - k)), 268 + row * 96, 80
    left = look.icon(beat.kill.killer, 66, GOLD if beat.kill.mine else BLUE)
    right = look.icon(beat.kill.victim, 66, RED)
    name = look.letters.make(beat.kill.victim, 32, WHITE, edge=2)
    small = look.letters.make("처치" if beat.kill.mine else "도움", 24, GOLD if beat.kill.mine else BLUE, edge=1)  # fmt: skip
    wide = 300 + max(name.size[0], 60)
    shade(frame, x, y, wide, tall, (38, 22, 12), 0.78 * out)
    shade(frame, x, y, 6, tall, GOLD if beat.kill.mine else BLUE, out)
    flash = max(0.0, 1 - s / 0.35)
    shade(frame, x, y, wide, tall, WHITE, 0.55 * flash)
    mid = y + tall // 2
    if left:
        paste(frame, left, x + 54, mid, opacity=out, center=True)
    paste(frame, small, x + 130, mid, opacity=out, center=True)
    if right:
        paste(frame, right, x + 206, mid, opacity=out, center=True)
    paste(frame, name, x + 254, mid - name.size[1] / 2, opacity=out)


def _word(frame, look: Look, beat: Beat, s: float) -> None:
    """가운데에 꽂히는 글자."""
    hold = 0.75 if beat.streak < 2 else 1.15
    if not beat.streak or not 0 <= s < hold + 0.3:
        return
    top, low, glow = TIERS[beat.streak - 1]
    size = (84, 128, 146, 160, 180)[beat.streak - 1]
    sprite = look.letters.make(beat.word, size, top, low=low, edge=5, glow=glow, lean=0.16)  # fmt: skip
    slam = 1 + 1.5 * math.exp(-16 * s) + 0.05 * s
    gone = min(1.0, max(0.0, (s - hold) / 0.3))
    y = H * 0.27
    if beat.streak >= 2:  # 글자 뒤로 지나가는 빛줄기
        k, half = _ease(s / 0.35), int(sprite.size[0] * 0.75)
        for dy, h in ((-size * 0.62, 4), (size * 0.62, 4)):
            w = int(2 * half * k)
            shade(frame, int(W / 2 - w / 2), int(y + dy), w, h, low, 0.9 * (1 - gone))
    paste(frame, sprite, W / 2, y - 30 * gone, scale=slam, opacity=min(1, s / 0.05) * (1 - gone), center=True)  # fmt: skip


def _title(frame, look: Look, scene: Scene, number: str, s: float) -> None:
    if s > 2.7:
        return
    k, out = _ease((s - 0.1) / 0.35), 1 - max(0.0, (s - 2.35) / 0.35)
    x = int(56 - 760 * (1 - k))
    text = look.letters.make(scene.title, 46, WHITE, edge=2)
    tag = look.letters.make("BEST SCENE" if scene.best else number, 26, (30, 20, 10), edge=0)  # fmt: skip
    shade(frame, x, 132, 8, 104, GOLD, out)
    shade(frame, x + 8, 132, text.size[0] + 44, 104, (38, 22, 12), 0.72 * out)
    shade(frame, x + 24, 142, tag.size[0] + 12, 32, GOLD, out)
    paste(frame, tag, x + 30, 158 - tag.size[1] / 2, opacity=out)
    paste(frame, text, x + 22, 204 - text.size[1] / 2, opacity=out)


def _whip(frame: np.ndarray, k: float, side: int) -> np.ndarray:
    """k 0→1: 옆으로 끌리며 흐려진다."""
    if k <= 0:
        return frame
    wide = int(8 + 190 * k)
    m = np.float32([[1, 0, side * 520 * k * k], [0, 1, 0]])
    frame = cv2.warpAffine(frame, m, (W, H), borderMode=cv2.BORDER_REFLECT)
    return cv2.blur(frame, (wide, 1))


def _edge(frame, n: int, total: int) -> np.ndarray:
    """장면의 처음과 끝 6장."""
    frame = _whip(frame, (6 - n) / 6, 1)
    return _whip(frame, (n - (total - 7)) / 6, -1)


def _progress(frame, done: float) -> None:
    shade(frame, 0, H - 6, W, 6, (20, 12, 8), 0.6)
    shade(frame, 0, H - 6, max(1, int(W * done)), 6, (70, 190, 250), 1)


def _cover(look: Look, me: str) -> np.ndarray:
    art = look.art.splash(me) if look.art else None
    return art if art is not None else backdrop()


def _intro(look: Look, cover: np.ndarray, me: str, line: str):
    """챔피언 그림이 다가오고 빛이 지나가며 이름이 꽂힌다."""
    name = look.letters.make(me, 190, (255, 255, 255), low=(120, 205, 245), edge=6, glow=(120, 70, 20), lean=0.14)  # fmt: skip
    sub = look.letters.make("HIGHLIGHTS", 62, GOLD, edge=2, lean=0.14)
    score = look.letters.make(line, 40, WHITE, edge=2)
    k = np.linspace(1, 0, W, dtype=np.float32)
    dark = cv2.merge([np.tile((255 * (1 - 0.72 * k)).astype(np.uint8), (H, 1))] * 3)
    total = round(INTRO * FPS)
    for n in range(total):
        s = n / FPS
        zoom = 1.06 + 0.05 * s + 0.35 * math.exp(-7 * s)
        f = _camera(cover, zoom, W / 2, H / 2, 0, 0).copy()
        f = cv2.multiply(f, dark, scale=1 / 255)
        sweep = np.zeros((H // 4, W // 4, 3), np.uint8)
        x = int((-0.3 + 1.7 * s / 1.3) * W / 4)
        cv2.line(sweep, (x + 60, 0), (x - 60, H // 4), (130, 150, 170), 26)
        add_light(f, cv2.resize(cv2.GaussianBlur(sweep, (0, 0), 12), (W, H)))
        u = s - 0.3
        if u > 0:
            paste(f, name, 110 - 24 * math.exp(-4 * u), 300, scale=1 + 0.8 * math.exp(-15 * u), opacity=min(1, u / 0.06))  # fmt: skip
        for sprite, at, y in ((sub, 0.55, 680), (score, 0.8, 790)):
            e = _ease((s - at) / 0.4)
            paste(f, sprite, 130 - 300 * (1 - e), y, opacity=e)
        shade(f, 134, 770, int(520 * _ease((s - 0.65) / 0.5)), 4, GOLD, 1)
        if 0 <= u < 0.3:
            f = cv2.addWeighted(f, 1, np.full_like(f, 255), 0.5 * math.exp(-12 * u), 0)
        yield _edge(f, 6 + n, total + 6)


def _outro(look: Look, cover: np.ndarray, me: str, stats: Sequence[tuple[str, str]]):
    soft = cv2.GaussianBlur(cover, (0, 0), 14)
    soft = cv2.convertScaleAbs(soft, alpha=0.38)
    face = look.icon(me, 190, GOLD)
    total = round(OUTRO * FPS)
    for n in range(total):
        s = n / FPS
        f = _camera(soft, 1.04 + 0.03 * s, W / 2, H / 2, 0, 0).copy()
        if face:
            paste(f, face, W / 2, 300, scale=0.6 + 0.4 * _ease(s / 0.4), opacity=min(1, s / 0.2), center=True)  # fmt: skip
        paste(f, look.letters.make(me, 74, WHITE, low=GOLD, edge=3), W / 2, 470, opacity=min(1, s / 0.3), center=True)  # fmt: skip
        for i, (label, value) in enumerate(stats):
            u = s - 0.35 - 0.18 * i
            x = W / 2 + (i - (len(stats) - 1) / 2) * 380
            if u > 0:
                paste(f, look.letters.make(value, 104, (255, 255, 255), low=(120, 205, 245), edge=4, glow=(120, 70, 20)), x, 660, scale=1 + 0.9 * math.exp(-14 * u), opacity=min(1, u / 0.06), center=True)  # fmt: skip
                paste(f, look.letters.make(label, 34, GOLD, edge=2), x, 770, opacity=_ease(u / 0.3), center=True)  # fmt: skip
        gone = max(0.0, (s - OUTRO + 0.5) / 0.5)
        f = cv2.convertScaleAbs(f, alpha=1 - gone) if gone else f
        yield _edge(f, n, total + 20)


def _frames(ffmpeg, video, scene: Scene, shots, beats, look: Look, hands: Hands | None, number: str):  # fmt: skip
    """장면 하나를 한 장씩 그린다."""
    total, n = len(shots), 0
    seconds = [b.frame / FPS for b in beats]
    last_mine = max((b.frame for b in beats if b.streak), default=None)
    centers = []
    for b in beats:  # 마우스가 있던 곳이 싸운 곳에 가깝다. 모르면 화면 가운데
        p = hands.at(b.kill.at_ms) if hands else None
        centers.append(p or (W / 2, H / 2))
    for part, (a, b) in enumerate(scene.parts):
        wanted = [t for i, t in shots if i == part]
        first, current, at = n, None, -1
        source = read_frames(ffmpeg, video, a, b - a + 100, SOURCE_FPS)
        try:
            for t in wanted:
                index = round((t - a) * SOURCE_FPS / 1000)
                while at < index:
                    nxt = next(source, None)
                    if nxt is None:
                        break
                    current, at = nxt, at + 1
                if current is None:
                    current = np.zeros((H, W, 3), np.uint8)
                f, s = current.copy(), n / FPS
                if hands:
                    hands.draw(f, t)
                zoom, dx, dy, cx, cy, white, split, ray = 1.0, 0.0, 0.0, W / 2, H / 2, 0.0, 0, 0.0  # fmt: skip
                for i, beat in enumerate(beats):
                    u = s - seconds[i]
                    if not 0 <= u < 1.4:
                        continue
                    big = 0.55 if not beat.streak else 0.8 + 0.2 * beat.streak
                    zoom += 0.13 * big * math.exp(-3.4 * u)
                    shake = 13 * big * math.exp(-7 * u)
                    dx += shake * math.sin(71 * u + i)
                    dy += shake * math.cos(57 * u + i)
                    cx, cy = centers[i]
                    white = max(white, 0.55 * min(1, big) * math.exp(-13 * u))
                    split = max(split, round(12 * big * math.exp(-11 * u)))
                    if beat.streak >= 2:
                        ray = max(ray, 0.75 * math.exp(-2.6 * u))
                    color = TIERS[max(0, beat.streak - 1)][1] if beat.streak else BLUE
                    _burst(f, *centers[i], u, color, beat.kill.at_ms % 9973, min(1.5, big))  # fmt: skip
                white = max(white, 0.35 * math.exp(-0.9 * (n - first)) if part else 0)
                f = look.grade(_camera(f, zoom, cx, cy, dx, dy))
                if split:
                    f[:, :, 2] = np.roll(f[:, :, 2], split, axis=1)
                    f[:, :, 0] = np.roll(f[:, :, 0], -split, axis=1)
                if ray > 0.03:
                    add_light(f, cv2.convertScaleAbs(look.rays, alpha=ray))
                if white > 0.01:
                    f = cv2.addWeighted(f, 1, np.full_like(f, 255), white, 0)
                if last_mine is not None:  # 느려지는 동안 위아래를 좁혀 영화처럼
                    near = abs(n - last_mine - 6) / FPS
                    bar = int(64 * _ease(1.4 - near / 0.9)) if near < 1.26 else 0
                    if bar:
                        f[:bar] = f[H - bar :] = 0
                _title(f, look, scene, number, s)
                live = [i for i in range(len(beats)) if 0 <= s - seconds[i] < 3.4]
                for row, i in enumerate(live[-5:]):
                    _card(f, look, beats[i], s - seconds[i], row)
                shown = [i for i, b2 in enumerate(beats) if b2.streak and seconds[i] <= s]  # fmt: skip
                if shown:
                    _word(f, look, beats[shown[-1]], s - seconds[shown[-1]])
                yield _edge(f, n, total)
                n += 1
        finally:
            source.close()


# ------------------------------------------------------------------ 소리
def _noise(n: int, low: float, high: float, seed: int) -> np.ndarray:
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    hz = np.fft.rfftfreq(n, 1 / RATE)
    spectrum *= np.exp(-((np.log2(np.maximum(hz, 1) / math.sqrt(low * high)) / math.log2(high / low)) ** 2) * 4)  # fmt: skip
    out = np.fft.irfft(spectrum, n)
    return (out / (np.abs(out).max() + 1e-9)).astype(np.float32)


def _whoosh() -> np.ndarray:
    n = int(RATE * 0.5)
    t = np.arange(n) / RATE
    return _noise(n, 500, 5000, 1) * np.exp(-(((t - 0.22) / 0.1) ** 2)) * 0.45


def _hit(big: float) -> np.ndarray:
    """낮게 쿵 하는 소리. 높은 음은 쓰지 않는다."""
    n = int(RATE * 0.9)
    t = np.arange(n) / RATE
    boom = np.sin(2 * math.pi * (46 * t + 5.5 * (1 - np.exp(-18 * t)))) * np.exp(-5 * t)
    snap = _noise(n, 300, 3500, 2) * np.exp(-38 * t)
    return ((0.75 * boom + 0.4 * snap) * min(1.0, 0.55 + 0.15 * big)).astype(np.float32)


def _add(track: np.ndarray, at_s: float, sound: np.ndarray) -> None:
    a = max(0, round(at_s * RATE))
    sound = sound[: max(0, len(track) - a)]
    track[a : a + len(sound)] += sound[:, None] if sound.ndim == 1 else sound


def beat_track(seconds: float) -> np.ndarray:
    """소리 없는 녹화에 까는 반주: 북과 낮은 음만 쓴다."""
    out = np.zeros((int(seconds * RATE), 2), np.float32)
    step = 60 / 140 / 2
    t = np.arange(int(RATE * 0.35)) / RATE
    kick = np.sin(2 * math.pi * (48 * t + 4 * (1 - np.exp(-28 * t)))) * np.exp(-9 * t)
    snare = _noise(len(t), 900, 5000, 3) * np.exp(-17 * t) * 0.5
    hat = _noise(len(t), 6000, 12000, 4) * np.exp(-75 * t) * 0.16
    long = np.arange(int(RATE * step * 2)) / RATE
    notes = (55.0, 55.0, 43.65, 49.0)
    bass = []
    for hz in notes:
        wave = sum(np.sin(2 * math.pi * hz * h * long) / h**1.6 for h in (1, 2, 3, 4))
        edge = np.minimum(1, np.minimum(long / 0.01, (long[-1] - long) / 0.06))
        bass.append(0.3 * wave * edge)
    for i in range(int(seconds / step)):
        k = i % 16
        if k in (0, 3, 6, 10):
            _add(out, i * step, kick)
        if k in (4, 12):
            _add(out, i * step, snare)
        _add(out, i * step, hat * (1.0 if k % 2 else 0.6))
        if k % 2 == 0:
            _add(out, i * step, bass[i // 16 % 4])
    fade = int(RATE * 1.2)
    out[-fade:] *= np.linspace(1, 0, len(out[-fade:]))[:, None]
    return out


def scene_sound(ffmpeg, video: Path, scene: Scene, shots) -> np.ndarray | None:
    """게임 소리를 화면과 같은 빠르기로 늘인다. 느린 장면은 소리도 낮고 느려진다."""
    out = []
    for part, (a, b) in enumerate(scene.parts):
        raw = read_sound(ffmpeg, video, a, b - a + 200)
        if raw is None:
            return None
        times = np.array([t for i, t in shots if i == part]) - a
        at = np.interp(np.arange(len(times) * RATE // FPS) * FPS / RATE, np.arange(len(times)), times)  # fmt: skip
        at = at * RATE / 1000
        grid = np.arange(len(raw))
        out.append(np.stack([np.interp(at, grid, raw[:, c], right=0) for c in (0, 1)], axis=1))  # fmt: skip
    return np.concatenate(out).astype(np.float32)


def _mix(total: int, starts, plans, sounds) -> np.ndarray:
    """전체 소리. starts 는 장면마다 시작하는 화면 번호."""
    seconds = total / FPS
    real = any(s is not None for s in sounds)
    track = (
        np.zeros((int(seconds * RATE), 2), np.float32)
        if real
        else beat_track(seconds) * 0.42
    )
    _add(track, 0.3, _hit(2) * 0.8)
    for start, (shots, beats), sound in zip(starts, plans, sounds, strict=True):
        if sound is not None:
            _add(track, start / FPS, sound)
        _add(track, start / FPS - 0.25, _whoosh() * (0.5 if real else 0.9))
        for b in beats:
            _add(track, (start + b.frame) / FPS, _hit(b.streak) * (0.45 if real else 0.9))  # fmt: skip
    return np.tanh(track * 1.1) * 0.9


# ------------------------------------------------------------------ 만들기
def render(
    video: Path,
    scenes: Sequence[Scene],
    out_dir: Path,
    ffmpeg: str,
    on_step: Callable[[str], None] = lambda _m: None,
    *,
    me: str = "",
    hands: Hands | None = None,
    art: ChampionArt | None = None,
    stats: Sequence[tuple[str, str]] = (),
    wait: Callable[[], None] = lambda: None,
) -> Path:
    """장면별 clip_01.mp4 … 와 모두 이어 붙인 highlights.mp4 를 만든다.

    wait: 이따금 부른다. 게임이 시작되면 끝날 때까지 여기서 멈춰 게임을 방해하지 않는다.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in (*out_dir.glob("clip_*.mp4"), *out_dir.glob("raw_*.mp4")):
        old.unlink()  # 전에 만든 장면이 섞이지 않게
    look = Look(Letters(ffmpeg), art)
    cover = _cover(look, me)
    plans = [plan(s) for s in scenes]
    sizes = [round(INTRO * FPS), *(len(p[0]) for p in plans), round(OUTRO * FPS)]
    total, drawn = sum(sizes), 0
    line = "   ".join(f"{label} {value}" for label, value in stats)

    def save(name: str, frames, bar: bool) -> Path:
        nonlocal drawn
        path = out_dir / name
        with Writer(ffmpeg, path) as w:
            for f in frames:
                if drawn % 15 == 0:
                    wait()
                drawn += 1
                if bar:
                    _progress(f, drawn / total)
                w.write(f)
        return path

    raws: list[Path] = []
    try:
        on_step("시작 화면 만드는 중")
        raws.append(save("raw_intro.mp4", _intro(look, cover, me or "하이라이트", line), False))  # fmt: skip
        for i, (s, (shots, beats)) in enumerate(zip(scenes, plans, strict=True), 1):
            on_step(f"장면 {i}/{len(scenes)} 꾸미는 중")
            frames = _frames(ffmpeg, video, s, shots, beats, look, hands, f"{i} / {len(scenes)}")  # fmt: skip
            raws.append(save(f"raw_{i:02d}.mp4", frames, True))
        raws.append(save("raw_outro.mp4", _outro(look, cover, me, stats), False))
        on_step("소리를 넣고 이어 붙이는 중")
        sounds = [
            scene_sound(ffmpeg, video, s, p[0])
            for s, p in zip(scenes, plans, strict=True)
        ]
        starts = [sum(sizes[: i + 1]) for i in range(len(scenes))]
        track = _mix(total, starts, plans, sounds)
        for i, start in enumerate(starts, 1):
            a, b = start * RATE // FPS, (start + sizes[i]) * RATE // FPS
            join(ffmpeg, [raws[i]], track[a:b], out_dir / f"clip_{i:02d}.mp4")
        join(ffmpeg, raws, track, out_dir / "highlights.mp4")
    finally:
        for raw in out_dir.glob("raw_*.mp4"):
            raw.unlink(missing_ok=True)
    return out_dir / "highlights.mp4"

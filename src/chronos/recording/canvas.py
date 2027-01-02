"""영상에 그림을 얹는 공통 도구: FFmpeg 로 풀고 → 한 장씩 그리고 → FFmpeg 로 묶는다 (Role A).

하이라이트(effects)와 피드백 영상(feedback_video)이 함께 쓴다.
한글은 OpenCV 가 못 그리므로 FFmpeg drawtext 로 한 번만 그려 두고 오려 붙인다.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import urllib.request
import wave
from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Self

import cv2
import numpy as np

from chronos.recording.session_format import INPUTS_FILE, iter_jsonl
from chronos.recording.timeline import SessionTimeline

W, H, FPS = 1920, 1080, 30
RATE = 48_000
# 색은 모두 OpenCV 순서 (파랑, 초록, 빨강)
GOLD, WHITE, DARK = (120, 205, 245), (245, 248, 250), (30, 18, 10)
BLUE, RED, MINT = (255, 170, 60), (80, 80, 245), (215, 235, 90)
FONTS = (
    "C:/Windows/Fonts/malgunbd.ttf",
    "/mnt/c/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/mnt/c/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
)
LATIN_FONTS = (
    "C:/Windows/Fonts/bahnschrift.ttf",
    "/mnt/c/Windows/Fonts/bahnschrift.ttf",
)
# 관제에서 돌릴 때 검은 창을 띄우지 않고, 게임보다 낮은 순위로 돌린다 (Windows)
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
    subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0
)


def run(cmd: Sequence[str], cwd: Path | None = None) -> bytes:
    r = subprocess.run(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        creationflags=FLAGS,
    )
    if r.returncode:
        tail = r.stderr.decode("utf-8", "replace")[-400:]
        raise RuntimeError(f"FFmpeg 실패: {tail}")
    return r.stdout


# ------------------------------------------------------------------ 영상 읽고 쓰기
def read_frames(
    ffmpeg: str,
    video: Path,
    start_ms: float,
    length_ms: float,
    fps: float = FPS,
    *,
    rough: bool = False,
) -> Iterator[np.ndarray]:
    """start_ms 부터 일정한 간격의 화면. 영상이 먼저 끝나면 거기서 멈춘다.

    rough: 1초마다 있는 온전한 화면만 풀어 훨씬 빠르다. 시각이 1초까지 어긋날 수 있다.
    """
    cmd = [ffmpeg, "-loglevel", "error", *(["-skip_frame", "nokey"] if rough else [])]
    cmd += ["-ss", f"{max(0, start_ms) / 1000:.3f}"]
    cmd += ["-t", f"{length_ms / 1000:.3f}", "-i", str(video), "-an"]
    cmd += ["-vf", f"fps={fps}:start_time=0,scale={W}:{H}:flags=bilinear,setsar=1"]
    cmd += ["-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    size = W * H * 3
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=size,
        creationflags=FLAGS,
    ) as p:
        try:
            while len(raw := p.stdout.read(size)) == size:
                yield np.frombuffer(raw, np.uint8).reshape(H, W, 3).copy()
        finally:
            p.kill()


class Writer:
    """그린 화면을 소리 없는 mp4 로 묶는다."""

    def __init__(self, ffmpeg: str, path: Path, fps: int = FPS) -> None:
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo"]
        cmd += ["-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
        cmd += ["-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19"]
        cmd += ["-pix_fmt", "yuv420p", "-g", str(fps * 2), str(path)]
        self._log = tempfile.TemporaryFile()  # noqa: SIM115 - close() 에서 닫는다
        self._p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stderr=self._log, creationflags=FLAGS
        )
        self.frames = 0

    def write(self, frame: np.ndarray) -> None:
        self._p.stdin.write(frame.tobytes())
        self.frames += 1

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind, *_exc) -> None:
        if kind is not None:
            self._p.kill()
        try:
            self._p.stdin.close()
        except OSError:
            pass
        code = self._p.wait()
        self._log.seek(0)
        tail = self._log.read()[-400:].decode("utf-8", "replace")
        self._log.close()
        if kind is None and code:
            raise RuntimeError(f"FFmpeg 실패: {tail}")


def join(
    ffmpeg: str, parts: Sequence[Path], sound: np.ndarray | None, out: Path
) -> None:
    """같은 설정으로 만든 조각들을 다시 압축하지 않고 잇고 소리를 붙인다."""
    listing = out.with_suffix(".txt")
    wav, making = out.with_suffix(".wav"), out.with_name("making.mp4")
    listing.write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0"]
    cmd += ["-i", listing.name]
    try:
        if sound is not None:
            write_wav(wav, sound)
            cmd += ["-i", wav.name, "-map", "0:v", "-map", "1:a"]
            cmd += ["-c:a", "aac", "-b:a", "192k"]
        cmd += ["-c:v", "copy", "-movflags", "+faststart", making.name]
        run(cmd, out.parent)
        making.replace(out)  # 도중에 끊겨도 전에 만든 영상이 깨지지 않게 끝나고 바꾼다
    finally:
        for f in (listing, wav, making):
            f.unlink(missing_ok=True)


def write_wav(path: Path, sound: np.ndarray) -> None:
    pcm = (np.clip(sound, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(RATE)
        f.writeframes(pcm.tobytes())


def read_sound(
    ffmpeg: str, video: Path, start_ms: float, length_ms: float
) -> np.ndarray | None:
    """녹화에 들어 있는 소리 (n, 2). 소리 없는 녹화면 None."""
    cmd = [ffmpeg, "-loglevel", "error", "-ss", f"{max(0, start_ms) / 1000:.3f}"]
    cmd += ["-t", f"{length_ms / 1000:.3f}", "-i", str(video), "-map", "0:a:0"]
    cmd += ["-ac", "2", "-ar", str(RATE), "-f", "s16le", "-"]
    try:
        raw = run(cmd)
    except RuntimeError:
        return None
    data = np.frombuffer(raw[: len(raw) // 4 * 4], "<i2").reshape(-1, 2)
    return data.astype(np.float32) / 32768 if len(data) else None


# ------------------------------------------------------------------ 오려 붙이는 그림
@dataclass(frozen=True)
class Sprite:
    color: np.ndarray  # (h, w, 3) 0~255
    alpha: np.ndarray  # (h, w) 0~1

    @property
    def size(self) -> tuple[int, int]:
        return self.alpha.shape[1], self.alpha.shape[0]


def paste(
    frame: np.ndarray,
    sprite: Sprite,
    x: float,
    y: float,
    *,
    opacity: float = 1.0,
    scale: float = 1.0,
    center: bool = False,
) -> None:
    """(x, y) 는 왼쪽 위, center 면 가운데. 화면 밖으로 나간 부분은 잘린다."""
    if opacity <= 0.004:
        return
    color, alpha = sprite.color, sprite.alpha
    if abs(scale - 1) > 0.004:
        size = (max(1, round(alpha.shape[1] * scale)), max(1, round(alpha.shape[0] * scale)))  # fmt: skip
        color = cv2.resize(color, size, interpolation=cv2.INTER_LINEAR)
        alpha = cv2.resize(alpha, size, interpolation=cv2.INTER_LINEAR)
    h, w = alpha.shape
    x0, y0 = round(x - w / 2 if center else x), round(y - h / 2 if center else y)
    a, b = max(0, x0), max(0, y0)
    c, d = min(frame.shape[1], x0 + w), min(frame.shape[0], y0 + h)
    if c <= a or d <= b:
        return
    cut = np.s_[b - y0 : d - y0, a - x0 : c - x0]
    k = (alpha[cut] * min(1.0, opacity))[..., None]
    roi = frame[b:d, a:c]
    roi[:] = (roi * (1 - k) + color[cut] * k).astype(np.uint8)


def add_light(frame: np.ndarray, light: np.ndarray, x: int = 0, y: int = 0) -> None:
    h, w = light.shape[:2]
    roi = frame[y : y + h, x : x + w]
    cv2.add(roi, light, dst=roi)


def shade(frame: np.ndarray, x: int, y: int, w: int, h: int, color, k: float) -> None:
    """반투명한 네모."""
    roi = frame[max(0, y) : y + h, max(0, x) : x + w]
    if roi.size and k > 0:
        roi[:] = (roi * (1 - k) + np.array(color, np.float32) * k).astype(np.uint8)


class Letters:
    """글자를 그림으로 만든다. 같은 글자는 한 번만 그린다. 글꼴이 없으면 빈 그림."""

    def __init__(self, ffmpeg: str) -> None:
        self.ffmpeg = ffmpeg
        self.font = next((f for f in FONTS if os.path.isfile(f)), None)
        self.latin = next((f for f in LATIN_FONTS if os.path.isfile(f)), self.font)
        self._made: dict[tuple, Any] = {}

    def mask(self, text: str, size: int, latin: bool = False) -> np.ndarray:
        """여백을 잘라 낸 글자 모양 (0~255)."""
        key = (text, size, latin)
        if key in self._made:
            return self._made[key]
        out = np.zeros((size, 1), np.uint8)
        if self.font and text.strip():
            w, h = int(size * (len(text) + 2)), int(size * 1.8)
            font = (self.latin if latin else self.font).replace(":", r"\:")
            draw = (
                f"drawtext=fontfile='{font}':textfile=t.txt:expansion=none:"
                f"fontsize={size}:fontcolor=white:x={size // 2}:y=(h-text_h)/2,format=gray"
            )
            with tempfile.TemporaryDirectory() as folder:
                # 특수문자 문제를 피하려고 글자는 파일로 넘긴다
                (Path(folder) / "t.txt").write_text(text, encoding="utf-8")
                raw = run(
                    [self.ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i",
                     f"color=black:s={w}x{h}:r=1:d=1", "-vf",
                     draw,
                     "-frames:v", "1", "-f", "rawvideo", "-"], Path(folder))  # fmt: skip
            full = np.frombuffer(raw[: w * h], np.uint8).reshape(h, w)
            xs = np.flatnonzero(full.max(axis=0) > 20)
            if len(xs):  # 줄을 맞추려고 세로 여백은 남긴다
                out = full[:, xs[0] : xs[-1] + 1].copy()
        self._made[key] = out
        return out

    def make(
        self,
        text: str,
        size: int,
        color: Sequence[int] = WHITE,
        *,
        low: Sequence[int] | None = None,
        edge: int = 2,
        glow: Sequence[int] | None = None,
        lean: float = 0.0,
        latin: bool = False,
    ) -> Sprite:
        """low: 아래쪽 색(세로로 번짐), edge: 테두리 두께, glow: 번지는 빛, lean: 기울기."""
        key = (text, size, tuple(color), low and tuple(low), edge, glow and tuple(glow), lean, latin)  # fmt: skip
        if key in self._made:
            return self._made[key]
        m = self.mask(text, size, latin)
        pad = edge + (size // 2 if glow else 4)
        m = cv2.copyMakeBorder(m, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)
        h, w = m.shape
        if lean:
            extra = int(h * lean)
            m = cv2.warpAffine(m, np.float32([[1, -lean, extra], [0, 1, 0]]), (w + extra, h))  # fmt: skip
            w += extra
        face = m.astype(np.float32)[..., None] / 255
        k = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
        k = np.clip((k - 0.35) / 0.35, 0, 1)
        top = np.array(color, np.float32)
        paint = top * (1 - k) + np.array(low or color, np.float32) * k
        paint = np.broadcast_to(paint, (h, w, 3))
        alpha = np.zeros((h, w), np.float32)
        back = np.zeros((h, w, 3), np.float32)
        if glow:
            g = cv2.GaussianBlur(m, (0, 0), size / 7).astype(np.float32) / 255
            alpha = np.clip(g * 1.3, 0, 0.85)
            back[:] = glow
        if edge:
            ring = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * edge + 1,) * 2))  # fmt: skip
            e = (cv2.GaussianBlur(ring, (0, 0), 1).astype(np.float32) / 255)[..., None]
            back = back * (1 - e) + np.array(DARK, np.float32) * e
            alpha = np.maximum(alpha, e[..., 0] * 0.9)
        sprite = Sprite(
            back * (1 - face) + paint * face, np.maximum(alpha, face[..., 0])
        )
        self._made[key] = sprite
        return sprite

    def lines(self, text: str, size: int, width: int) -> list[str]:
        """폭에 맞춰 낱말 단위로 줄을 나눈다."""
        out: list[str] = []
        for word in text.split():
            longer = f"{out[-1]} {word}" if out else word
            if out and self.mask(longer, size).shape[1] <= width:
                out[-1] = longer
            else:
                out.append(word)
        return out


# ------------------------------------------------------------------ 챔피언 그림
DDRAGON = "https://ddragon.leagueoflegends.com"


class ChampionArt:
    """챔피언 그림을 받아 이 PC 에만 둔다. 인터넷이 안 되면 그림 없이 만든다."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._names: dict[str, str] | None = None
        self._base = ""

    def _get(self, url: str) -> bytes:
        with urllib.request.urlopen(url, timeout=8) as r:  # 주소는 고정
            return r.read()

    def _key(self, name: str) -> str | None:
        if self._names is None:
            self._names = {}
            version = json.loads(self._get(f"{DDRAGON}/api/versions.json"))[0]
            self._base = f"{DDRAGON}/cdn/{version}"
            data = json.loads(self._get(f"{self._base}/data/ko_KR/champion.json"))
            for key, row in data["data"].items():
                self._names[row["name"]] = self._names[key] = key
        return self._names.get(name)

    def _image(self, name: str, kind: str) -> np.ndarray | None:
        safe = "".join(c for c in name if c.isalnum())
        path = self.folder / f"{safe}_{kind}.img"
        try:
            if not path.is_file():
                key = self._key(name)
                if key is None:
                    return None
                url = (
                    f"{self._base}/img/champion/{key}.png"
                    if kind == "icon"
                    else f"{DDRAGON}/cdn/img/champion/splash/{key}_0.jpg"
                )
                self.folder.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self._get(url))
            # 한글 경로는 OpenCV 가 못 열어 바이트로 읽는다
            return cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)  # fmt: skip
        except (OSError, ValueError, KeyError, IndexError, cv2.error):
            return None

    def icon(self, name: str, size: int, ring: Sequence[int]) -> Sprite | None:
        image = self._image(name, "icon") if name else None
        if image is None:
            return None
        big = size * 2
        image = cv2.resize(image, (big, big), interpolation=cv2.INTER_CUBIC)
        alpha = np.zeros((big, big), np.uint8)
        cv2.circle(alpha, (size, size), size - 2, 255, -1, cv2.LINE_AA)
        cv2.circle(image, (size, size), size - 6, ring, 9, cv2.LINE_AA)
        image = cv2.resize(image, (size, size), interpolation=cv2.INTER_AREA)
        alpha = cv2.resize(alpha, (size, size), interpolation=cv2.INTER_AREA)
        return Sprite(image.astype(np.float32), alpha.astype(np.float32) / 255)

    def splash(self, name: str) -> np.ndarray | None:
        image = self._image(name, "splash") if name else None
        if image is None:
            return None
        k = max(W / image.shape[1], H / image.shape[0]) * 1.02
        image = cv2.resize(image, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        y, x = (image.shape[0] - H) // 2, (image.shape[1] - W) // 2
        return image[y : y + H, x : x + W].copy()


def backdrop() -> np.ndarray:
    """챔피언 그림이 없을 때 쓰는 배경."""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    k = ((x / W + y / H) / 2)[..., None]
    a, b = np.array((33, 16, 6), np.float32), np.array((134, 74, 27), np.float32)
    return (a * (1 - k) + b * k).astype(np.uint8)


# ------------------------------------------------------------------ 마우스와 키보드
CLICK = {"left": GOLD, "right": MINT}


class Hands:
    """녹화 때 남긴 마우스·키 기록. 시각은 모두 영상 ms."""

    def __init__(self, rows: Sequence[dict[str, Any]], zero_ms: int, size: tuple[int, int]):  # fmt: skip
        # 좌표는 게임 화면의 실제 픽셀이다. 예전 녹화는 영역을 작게 적었어도 좌표 자체는 맞다
        kx, ky = W / size[0], H / size[1]
        self.times: list[int] = []
        self.points: list[tuple[float, float]] = []
        self.clicks: list[tuple[int, float, float, str]] = []
        self.keys: list[tuple[int, int, str]] = []
        down: dict[str, int] = {}
        for r in rows:
            t, kind = int(r["t_ms"]) - zero_ms, r["type"]
            if r.get("x") is not None:
                p = (r["x"] * kx, r["y"] * ky)
                if kind == "mouse_down":
                    self.clicks.append((t, *p, r.get("button") or "left"))
                self.times.append(t)
                self.points.append(p)
            elif kind == "key_down":
                down[r["key"]] = t
            elif kind == "key_up" and r["key"] in down:
                self.keys.append((down.pop(r["key"]), t, r["key"]))
        self.keys.sort()

    @classmethod
    def load(cls, folder: Path, line: SessionTimeline, video: Path) -> Hands:
        cap = cv2.VideoCapture(str(video))
        size = (int(cap.get(3)) or W, int(cap.get(4)) or H)
        cap.release()
        path = folder / INPUTS_FILE
        rows = [r for _, r in iter_jsonl(path)] if path.is_file() else []
        return cls(rows, line.video_start_t_ms, size)

    def at(self, ms: float, within: int = 1500) -> tuple[float, float] | None:
        """그때 마우스 위치. 가까운 기록이 없으면 None."""
        i = bisect_right(self.times, ms) - 1
        return self.points[i] if i >= 0 and ms - self.times[i] <= within else None

    def pressed(self, ms: float, hold: int = 250) -> set[str]:
        """누르고 있는 키. 짧게 누른 것도 보이게 조금 더 켜 둔다."""
        return {k for a, b, k in self.keys if a <= ms < max(b, a + hold)}

    def draw(
        self, frame: np.ndarray, ms: float, tail: int = 420, strength: float = 1.0
    ) -> None:
        """마우스가 지나간 길(빛나는 꼬리)과 클릭한 자리(퍼지는 원)."""
        i, j = bisect_left(self.times, ms - tail), bisect_right(self.times, ms)
        path = list(zip(self.times[i:j], self.points[i:j], strict=True))
        rings = [c for c in self.clicks if 0 <= ms - c[0] < 420]
        spots = [p for _, p in path] + [(c[1], c[2]) for c in rings]
        if not spots:
            return
        pad = 70
        x0 = max(0, int(min(p[0] for p in spots)) - pad)
        y0 = max(0, int(min(p[1] for p in spots)) - pad)
        x1 = min(W, int(max(p[0] for p in spots)) + pad)
        y1 = min(H, int(max(p[1] for p in spots)) + pad)
        if x1 - x0 < 4 or y1 - y0 < 4:
            return
        light = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)

        def spot(p: Sequence[float]) -> tuple[int, int]:
            return round((p[0] - x0) * 16), round((p[1] - y0) * 16)

        for (ta, a), (tb, b) in pairwise(path):
            # 화면 밖에 나갔다 온 사이는 잇지 않는다
            if tb - ta > 120 and abs(a[0] - b[0]) + abs(a[1] - b[1]) > 60:
                continue
            k = max(0.0, 1 - (ms - tb) / tail)
            color = [c0 * (1 - k) + c1 * k for c0, c1 in zip((200, 70, 40), (255, 225, 120), strict=True)]  # fmt: skip
            color = [c * k for c in color]
            cv2.line(light, spot(a), spot(b), color, max(2, round(9 * k)), cv2.LINE_AA, 4)  # fmt: skip
        for t, x, y, button in rings:
            k = (ms - t) / 420
            color = [c * (1 - k) for c in CLICK.get(button, GOLD)]
            cv2.circle(light, spot((x, y)), round((10 + 44 * (1 - (1 - k) ** 3)) * 16), color, 4, cv2.LINE_AA, 4)  # fmt: skip
        small = cv2.resize(light, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
        soft = cv2.GaussianBlur(small, (0, 0), 3)
        soft = cv2.resize(soft, (light.shape[1], light.shape[0]))
        glow = cv2.add(light, soft)
        if strength < 1:
            glow = cv2.convertScaleAbs(glow, alpha=strength)
        add_light(frame, glow, x0, y0)

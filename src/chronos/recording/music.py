"""하이라이트에 깔 노래에서 박자와 가장 센 부분을 찾는다 (Role A).

노래 파일은 저장소에 넣지 않는다. `<ARTIFACT_ROOT>/music` 에 둔 파일을 쓰고, 없으면 노래 없이 만든다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from chronos.recording.canvas import RATE, read_sound

MUSIC_DIR = "music"
KINDS = {".wav", ".mp3", ".m4a", ".flac", ".ogg"}
HOP = 480  # 10ms
SLOWEST, FASTEST = 84, 168  # 박자를 찾는 범위 (BPM). 두 배 차이는 이 안으로 모은다
LATE_S = 0.03  # 소리를 재는 창의 길이 때문에 박이 이만큼 일찍 잡힌다 (합성음으로 잰 값)


@dataclass(frozen=True)
class Song:
    title: str
    sound: np.ndarray  # (n, 2)
    beat_s: float  # 한 박의 길이
    drop_s: float  # 가장 세게 바뀌는 시각 (박 위)

    @property
    def length_s(self) -> float:
        return len(self.sound) / RATE


def onsets(sound: np.ndarray) -> np.ndarray:
    """10ms 마다 소리가 얼마나 갑자기 커졌는지."""
    mono = sound.mean(axis=1)
    n = (len(mono) - 2048) // HOP
    if n < 10:
        return np.zeros(1, np.float32)
    window, last, out = np.hanning(2048), None, np.zeros(n, np.float32)
    for i in range(0, n, 2000):  # 메모리를 아끼려고 나눠 계산한다
        at = np.arange(i, min(n, i + 2000))[:, None] * HOP + np.arange(2048)
        power = np.log1p(40 * np.abs(np.fft.rfft(mono[at] * window, axis=1))[:, :400])
        before = np.vstack([power[:1] if last is None else last, power[:-1]])
        out[i : i + len(power)] = np.maximum(power - before, 0).sum(axis=1)
        last = power[-1:]
    smooth = np.convolve(out, np.ones(41) / 41, "same")
    return np.maximum(out - smooth, 0)


def tempo(env: np.ndarray) -> float:
    """한 박의 길이(초). 곡 전체에서 빠르기가 일정하다고 본다."""
    at = np.arange(len(env))

    def strength(bpm: float) -> float:
        k = 2 * np.pi * bpm / 6000
        # 박마다 되풀이되는 정도. 반 박에도 소리가 있는 곡이 많아 함께 본다
        return abs(np.exp(-1j * k * at) @ env) + 0.5 * abs(np.exp(-2j * k * at) @ env)

    return 60 / max(np.arange(SLOWEST, FASTEST, 0.1), key=strength)


def phase(env: np.ndarray, beat_s: float, near_s: float) -> float:
    """near_s 둘레 15초에서 박이 떨어지는 시각 하나."""
    a, b = max(0, int((near_s - 15) * 100)), int((near_s + 15) * 100)
    at = np.arange(a, min(b, len(env)))
    k = 2 * np.pi / (beat_s * 100)
    angle = np.angle(np.exp(-1j * k * at) @ env[a:b])
    first = (-angle % (2 * np.pi)) / k / 100 + LATE_S
    return first + round((near_s - first) / beat_s) * beat_s


def drop(sound: np.ndarray, beat_s: float, first_s: float) -> float:
    """조용하다가 확 세지는 박. 앞뒤 네 마디와 바로 앞뒤 한 박을 함께 본다."""
    # 박을 조금 늦게 잡아도 첫 소리가 앞 박에 섞이지 않게 살짝 앞에서 잰다
    early = max(0.0, first_s - 0.04)
    step = beat_s * RATE
    count = int((len(sound) - early * RATE) / step)
    loud = np.array([
        np.sqrt((sound[int(early * RATE + i * step) :][: int(step)] ** 2).mean())
        for i in range(count)
    ])  # fmt: skip
    best, at = -1.0, 0
    for i in range(16, count - 32):
        rise = loud[i : i + 32].mean() - loud[i - 16 : i].mean()
        score = rise + 0.5 * loud[i : i + 32].mean() + 0.3 * (loud[i] - loud[i - 1])
        if score > best:
            best, at = score, i
    return first_s + at * beat_s


def load_song(ffmpeg: str, path: Path) -> Song | None:
    sound = read_sound(ffmpeg, path, 0, 15 * 60_000)
    if sound is None or len(sound) < 30 * RATE:
        return None
    title = re.sub(r"^\d{1,2}[\s._-]+", "", path.stem)  # 앞에 붙은 곡 번호는 뺀다
    return study(title or path.stem, sound)


def study(title: str, sound: np.ndarray) -> Song:
    env = onsets(sound)
    beat_s = tempo(env)
    rough = drop(sound, beat_s, phase(env, beat_s, 15) % beat_s)
    return Song(title, sound, beat_s, phase(env, beat_s, rough))


def find_songs(root: Path) -> list[Path]:
    folder = root / MUSIC_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in KINDS)

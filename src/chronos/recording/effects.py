"""하이라이트 영상 효과 (Role A). FFmpeg 필터만 쓰고 음원·그림 파일은 쓰지 않는다.

- 내 처치 순간: 확대했다 돌아오기, 번쩍임, 색 어긋남, "더블킬" 글자
- 장면마다 마지막 처치는 느리게
- 장면 사이: 가로로 흐려지며 휙 넘어가기 (가속·감속), "샤악" 소리
- 맨 앞: 짧은 시작 화면

소리는 잡음과 사인파로 합성한다. 녹화에는 원래 소리가 없다.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

W, H, FPS = 1920, 1080, 30
SLOW = 0.4  # 마지막 처치 둘레의 재생 속도
SLOW_BEFORE, SLOW_AFTER = 0.35, 0.45
SWIPE = 0.45  # 장면 전환 길이(초)
SWIPE_BLUR = 0.36
INTRO = 1.9
STREAK_MS = 10_000  # 이 안에 이어서 잡으면 연속 킬 (게임 표시와 같은 기준)
WORDS = ("처치", "더블킬", "트리플킬", "쿼드라킬", "펜타킬")
GOLD, WHITE = "0xf0d48a", "0xf5f1e6"
FONTS = (
    "C:/Windows/Fonts/malgunbd.ttf",
    "/mnt/c/Windows/Fonts/malgunbd.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/mnt/c/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
)


@dataclass(frozen=True)
class Scene:
    start_ms: int
    end_ms: int
    title: str
    kills_ms: tuple[int, ...] = ()  # 내 처치 시각 (영상 ms)


@dataclass(frozen=True)
class Beat:
    at: float  # 만든 장면 안의 시각(초)
    word: str


def streaks(kills_ms: Sequence[int]) -> list[tuple[int, str]]:
    """처치 시각 → (시각, 더블킬 같은 말). 간격이 길면 처음부터 다시 센다."""
    out: list[tuple[int, str]] = []
    n, last = 0, None
    for t in sorted(kills_ms):
        n = n + 1 if last is not None and t - last <= STREAK_MS else 1
        out.append((t, WORDS[min(n, len(WORDS)) - 1]))
        last = t
    return out


def plan(scene: Scene) -> tuple[float, tuple[float, float] | None, list[Beat]]:
    """(만든 장면 길이, 느리게 할 원본 구간, 처치 순간들). 느린 만큼 뒤 시각을 민다."""
    length = (scene.end_ms - scene.start_ms) / 1000
    marks = [
        ((t - scene.start_ms) / 1000, w)
        for t, w in streaks(scene.kills_ms)
        if scene.start_ms < t < scene.end_ms
    ]
    slow = None
    if marks:
        a, b = marks[-1][0] - SLOW_BEFORE, marks[-1][0] + SLOW_AFTER
        if a > 0.5 and b < length - 0.5:
            slow = (a, b)

    def moved(t: float) -> float:
        if slow is None or t <= slow[0]:
            return t
        inside = min(t, slow[1]) - slow[0]
        return slow[0] + inside / SLOW + max(0.0, t - slow[1])

    return moved(length), slow, [Beat(moved(t), w) for t, w in marks]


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


class _Text:
    """자막은 파일로 넘겨 특수문자 문제를 피한다. 글꼴이 없으면 자막만 뺀다."""

    def __init__(self, folder: Path):
        self.folder, self.files = folder, []
        self.font = next((f for f in FONTS if os.path.isfile(f)), None)

    def draw(self, text: str, options: str) -> list[str]:
        if not self.font:
            return []
        f = self.folder / f"text_{len(self.files):02d}.txt"
        f.write_text(text, encoding="utf-8")
        self.files.append(f)
        font = self.font.replace(":", r"\:")
        return [f"drawtext=fontfile='{font}':textfile={f.name}:{options}"]

    def clean(self) -> None:
        for f in self.files:
            f.unlink(missing_ok=True)


def _scene_filter(scene: Scene, number: str, text: _Text) -> tuple[str, float]:
    length, slow, beats = plan(scene)
    head = f"[0:v]fps={FPS},scale={W}:{H},setsar=1"
    if slow:
        a, b = slow
        head += (
            ",split=3[s0][s1][s2];"
            f"[s0]trim=0:{a:.3f},setpts=PTS-STARTPTS[p0];"
            f"[s1]trim={a:.3f}:{b:.3f},setpts=(PTS-STARTPTS)/{SLOW},"
            f"minterpolate=fps={FPS}:mi_mode=blend[p1];"
            f"[s2]trim=start={b:.3f},setpts=PTS-STARTPTS[p2];"
            "[p0][p1][p2]concat=n=3"
        )
    steps = []
    grade = "eq=contrast=1.06:saturation=1.16"
    if beats:
        punch = "+".join(f"gte(it,{b.at:.3f})*exp(-5*(it-{b.at:.3f}))" for b in beats)
        steps.append(
            f"zoompan=z='1+0.13*({punch})':d=1:x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2'"
            f":s={W}x{H}:fps={FPS}"
        )
        flash = "+".join(f"gte(t,{b.at:.3f})*exp(-11*(t-{b.at:.3f}))" for b in beats)
        grade += f":brightness='0.32*({flash})':eval=frame"
    steps.append(grade)
    steps += [
        f"rgbashift=rh=-10:bh=10:enable='between(t,{b.at:.3f},{b.at + 0.16:.3f})'"
        for b in beats
    ]
    steps.append("vignette=PI/5.5")
    slide = "78-700*pow(1-min(t/0.45,1),3)"
    fade = "if(lt(t,3.2),1,max(0,1-(t-3.2)/0.35))"
    common = f"borderw=3:bordercolor=black@0.75:alpha='{fade}':enable='lt(t,3.6)'"
    steps += text.draw(
        number, f"fontsize=30:fontcolor={GOLD}:x='{slide}':y=150:{common}"
    )
    steps += text.draw(
        scene.title, f"fontsize=52:fontcolor={WHITE}:x='{slide}':y=190:{common}"
    )
    for b in beats:
        s = f"(t-{b.at:.3f})"
        steps += text.draw(
            b.word,
            f"fontsize='120*(1+0.7*exp(-13*max({s},0)))':fontcolor={GOLD}:borderw=6:"
            f"bordercolor=0x0a1428:x=(w-tw)/2:y=h*0.33-th/2:"
            f"alpha='if(lt({s},0.75),1,max(0,1-({s}-0.75)/0.3))':"
            f"enable='between(t,{b.at:.3f},{b.at + 1.05:.3f})'",
        )
    # 전환 때 옆으로 끌리는 느낌: 장면의 처음과 끝만 가로로 흐린다
    steps.append(
        f"avgblur=sizeX=70:sizeY=1:enable='lt(t,{SWIPE_BLUR})+gt(t,{length - SWIPE_BLUR:.3f})'"
    )
    steps.append("format=yuv420p[v]")
    return head + "," + ",".join(steps), length


def _swipe(right: bool) -> str:
    """앞 장면을 밀어내며 다음 장면이 들어온다. 처음과 끝이 느린 움직임."""
    # P 는 1 → 0. ld(0) 은 밀린 거리
    move = "st(0,W*(1-P*P*(3-2*P)))"

    def pick(src: str, x: str) -> str:
        return (
            f"if(eq(PLANE,0),{src}0({x},Y),if(eq(PLANE,1),{src}1({x},Y),{src}2({x},Y)))"
        )

    if right:
        body = f"if(gte(X,ld(0)),{pick('a', 'X-ld(0)')},{pick('b', 'X-ld(0)+W')})"
    else:
        body = f"if(lt(X+ld(0),W),{pick('a', 'X+ld(0)')},{pick('b', 'X+ld(0)-W')})"
    return f"xfade=transition=custom:duration={SWIPE}:expr='{move};{body}'"


def joins(lengths: Sequence[float]) -> list[float]:
    """이어 붙일 영상 길이 → 전환이 시작되는 시각들."""
    out, end = [], lengths[0]
    for x in lengths[1:]:
        out.append(end - SWIPE)
        end += x - SWIPE
    return out


def _final_filter(lengths: Sequence[float], hits: Sequence[float]) -> str:
    n, parts = len(lengths), []
    for i in range(n):
        parts.append(f"[{i}:v]settb=AVTB,fps={FPS},format=yuv444p[c{i}]")
    last, starts = "c0", joins(lengths)
    for i, at in enumerate(starts, 1):
        parts.append(f"[{last}][c{i}]{_swipe(i % 2 == 0)}:offset={at:.3f}[x{i}]")
        last = f"x{i}"
    parts.append(f"[{last}]format=yuv420p[v]")
    total = sum(lengths) - SWIPE * (n - 1)
    parts.append(f"anullsrc=r=48000:cl=stereo:d={total:.3f}[q]")
    sounds = ["[q]"]
    for i, at in enumerate(starts):
        ms = round(at * 1000)
        parts.append(
            f"anoisesrc=d=0.55:c=pink:r=48000:a=0.9,highpass=f=700,lowpass=f=6500,"
            f"afade=t=in:d=0.24:curve=exp,afade=t=out:st=0.26:d=0.29,volume=0.75,"
            f"aformat=channel_layouts=stereo,adelay={ms}:all=1[w{i}]"
        )
        sounds.append(f"[w{i}]")
    for i, at in enumerate(hits):
        parts.append(
            "aevalsrc='0.85*sin(2*PI*(78-30*t)*t)*exp(-6*t)':d=0.7:s=48000,"
            f"aformat=channel_layouts=stereo,adelay={round(at * 1000)}:all=1[h{i}]"
        )
        sounds.append(f"[h{i}]")
    parts.append(
        f"{''.join(sounds)}amix=inputs={len(sounds)}:duration=first:normalize=0,"
        "alimiter=limit=0.9[a]"
    )
    return ";".join(parts)


def render(
    video: Path,
    scenes: Sequence[Scene],
    out_dir: Path,
    ffmpeg: str,
    on_step: Callable[[str], None] = lambda _m: None,
    *,
    heading: str = "HIGHLIGHTS",
) -> Path:
    """장면별 clip_01.mp4 … 와 모두 이어 붙인 highlights.mp4 를 만든다."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("clip_*.mp4"):  # 전에 만든 장면이 섞이지 않게
        old.unlink()
    text = _Text(out_dir)
    h264 = ["-c:v", "libx264", "-preset", "veryfast", "-r", str(FPS)]
    base = [ffmpeg, "-y", "-loglevel", "error"]
    try:
        lengths, hits, names = [INTRO], [], ["intro.mp4"]
        fade = "if(lt(t,0.15),0,min(1,(t-0.15)/0.3))"
        cover = [
            *text.draw(heading, f"fontsize=130:fontcolor={GOLD}:x='(w-tw)/2-500*pow(1-min(t/0.55,1),3)':y=h/2-th:alpha='{fade}'"),
            *text.draw(f"{len(scenes)}장면", f"fontsize=46:fontcolor={WHITE}:x='(w-tw)/2+500*pow(1-min(t/0.55,1),3)':y=h/2+50:alpha='{fade}'"),
        ]  # fmt: skip
        blur = f"avgblur=sizeX=70:sizeY=1:enable='gt(t,{INTRO - SWIPE_BLUR:.3f})'"
        _run([*base, "-f", "lavfi", "-i",
              f"gradients=s={W}x{H}:r={FPS}:d={INTRO}:c0=0x061021:c1=0x1b4a86:x0=0:y0=0:x1={W}:y1={H}:speed=0.03",
              "-vf", ",".join([*cover, "vignette=PI/4.5", blur, "format=yuv420p"]),
              *h264, "-crf", "18", "-t", str(INTRO), names[0]], out_dir)  # fmt: skip
        start = INTRO - SWIPE
        for i, s in enumerate(scenes, 1):
            on_step(f"장면 {i}/{len(scenes)} 효과 넣는 중")
            graph, length = _scene_filter(s, f"{i} / {len(scenes)}", text)
            name = f"clip_{i:02d}.mp4"
            _run([*base, "-ss", f"{s.start_ms / 1000:.3f}",
                  "-t", f"{(s.end_ms - s.start_ms) / 1000:.3f}", "-i", str(video),
                  "-filter_complex", graph, "-map", "[v]", "-an", *h264, "-crf", "19",
                  "-t", f"{length:.3f}", "-movflags", "+faststart", name], out_dir)  # fmt: skip
            hits += [start + b.at for b in plan(s)[2]]
            start += length - SWIPE
            names.append(name)
            lengths.append(length)
        on_step("장면을 이어 붙이는 중")
        inputs = [x for n in names for x in ("-i", n)]
        # 만드는 도중에 끊겨도 전에 만든 영상이 깨지지 않게 다른 이름으로 쓴 뒤 바꾼다
        _run([*base, *inputs, "-filter_complex", _final_filter(lengths, hits),
              "-map", "[v]", "-map", "[a]", *h264, "-crf", "20", "-c:a", "aac",
              "-movflags", "+faststart", "making.mp4"], out_dir)  # fmt: skip
        (out_dir / "making.mp4").replace(out_dir / "highlights.mp4")
    finally:
        text.clean()
        for name in ("intro.mp4", "making.mp4"):
            (out_dir / name).unlink(missing_ok=True)
    return out_dir / "highlights.mp4"

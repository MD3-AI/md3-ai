"""FFmpeg `ddagrab` 화면 녹화 (CAPTURE_OPTIONS.md 후보 A). Windows + FFmpeg 6.0 이상.

우리 코드는 FFmpeg 를 하위 프로세스로 켜고 끈다. 게임에는 아무것도 하지 않는다.
- 시작: `ffmpeg -f lavfi -i ddagrab=... -c:v h264_nvenc ... video.mp4`
- 끝: FFmpeg 표준 입력에 `q` 를 보내 파일을 정상 마무리 (강제 종료하면 mp4 가 깨질 수 있음)

FFmpeg 위치는 환경변수 `CHRONOS_FFMPEG` 또는 PATH 에서 찾는다 (개인 경로 고정 금지).

미확인: 첫 프레임 시각. 지금은 "프로세스를 켠 시각"을 `video_start_t_ms` 로 쓰고
경고를 남긴다. 실제 오차는 시험 R3(화면에 시계 띄워 비교)으로 잰다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Protocol


@dataclass(frozen=True)
class CaptureConfig:
    fps: int = 60
    encoder: str = "h264_nvenc"  # GPU PC 시험 기준. 없으면 libx264
    output_idx: int = 0  # 몇 번째 모니터
    region: tuple[int, int, int, int] | None = (
        None  # x, y, 너비, 높이 (None = 모니터 전체)
    )
    draw_mouse: bool = True
    quality: int = 23  # nvenc -cq / x264 -crf (낮을수록 고화질)


ENCODER_PREFERENCE = ("h264_nvenc", "h264_qsv", "libx264")  # 빠른(=게임 부담 적은) 순서


def find_ffmpeg() -> str | None:
    """FFmpeg 찾기: 환경변수 → PATH → winget 설치 위치 (사용자 폴더 기준, 개인 경로 고정 없음).

    winget 으로 막 설치하면 열려 있던 창의 PATH 에는 아직 안 잡히므로 설치 위치도 본다.
    """
    found = os.getenv("CHRONOS_FFMPEG") or shutil.which("ffmpeg")
    if found:
        return found
    local = os.getenv("LOCALAPPDATA")
    if not local:
        return None
    winget = Path(local) / "Microsoft" / "WinGet"
    link = winget / "Links" / "ffmpeg.exe"
    if link.exists():
        return str(link)
    for exe in sorted((winget / "Packages").glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe")):
        return str(exe)
    return None


def encoder_works(ffmpeg: str, encoder: str, *, timeout: float = 15.0) -> bool:
    """인코더가 이 PC 에서 실제로 돌아가는지 짧게 시험한다 (화면은 안 찍는다).

    FFmpeg 에 들어 있어도 그래픽카드가 없으면 실패한다 (예: NVIDIA 없는 PC 의 nvenc).
    합성 색 화면 0.2초를 인코딩해 버린다. 파일은 만들지 않는다.
    """
    pix = "nv12" if encoder == "h264_qsv" else "yuv420p"
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi"]
    cmd += ["-i", "color=c=black:s=640x360:r=30:d=0.2", "-pix_fmt", pix]
    cmd += ["-c:v", encoder, "-f", "null", "-"]
    try:
        out = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.returncode == 0


def pick_encoder(
    ffmpeg: str, candidates: tuple[str, ...] = ENCODER_PREFERENCE
) -> str | None:
    """이 PC 에서 되는 인코더 중 가장 빠른 것 (NVIDIA → Intel → CPU 순)."""
    for enc in candidates:
        if encoder_works(ffmpeg, enc):
            return enc
    return None


def build_command(ffmpeg: str, cfg: CaptureConfig, out_path: Path) -> list[str]:
    """FFmpeg 명령어 목록. 실행하지 않고 만들기만 한다 (테스트 가능)."""
    opts = [
        f"output_idx={cfg.output_idx}",
        f"framerate={cfg.fps}",
        f"draw_mouse={int(cfg.draw_mouse)}",
    ]
    if cfg.region is not None:
        x, y, w, h = cfg.region
        opts += [f"offset_x={x}", f"offset_y={y}", f"video_size={w}x{h}"]
    # -stats: 끝난 뒤 로그에서 실제 프레임 수·채운(dup)·버린(drop) 수를 읽기 위해 남긴다
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-stats", "-y"]
    cmd += ["-f", "lavfi", "-i", "ddagrab=" + ":".join(opts)]
    if cfg.encoder == "h264_nvenc":
        # ddagrab 은 GPU 메모리 프레임을 주고 nvenc 는 그대로 받을 수 있다
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", str(cfg.quality)]
    elif cfg.encoder == "h264_qsv":
        # 프레임을 CPU 로 내려받아 nv12 로 바꾼 뒤 넘긴다.
        # GPU 안에서 바로 넘기는 hwmap 은 바탕화면 시험에선 빨랐지만, 게임 중 실기에서
        # 초당 약 8장밖에 못 찍었다 (내장 그래픽 PC, 12-23). 이 방식은 게임 중 약 27fps.
        cmd += ["-vf", "hwdownload,format=bgra,format=nv12", "-c:v", "h264_qsv"]
        cmd += ["-global_quality", str(cfg.quality)]
    elif cfg.encoder == "libx264":
        # CPU 인코딩: GPU 프레임을 내려받아야 한다 (부하 큼)
        cmd += ["-vf", "hwdownload,format=bgra,format=yuv420p"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(cfg.quality)]
    else:
        raise ValueError(f"unsupported encoder: {cfg.encoder}")
    # 프레임 간격은 캡처된 그대로 둔다 (각 프레임에 실제 시각이 남는다).
    # 일정한 fps(CFR)로 빈칸을 복사해 채우면, 인코더가 느린 PC 에서 복사본까지 인코딩하느라
    # 더 밀리고 → 더 많이 채우는 악순환이 생긴다 (내장 그래픽 60fps 실기: 속도 0.2~0.6배, 강제 종료).
    # 1초마다 키프레임 + 조각 mp4: 강제 종료돼도 마지막 1초 정도만 잃고 재생된다.
    # (+faststart 는 끝날 때 파일 전체를 다시 써야 해서 종료가 늦고, 끊기면 통째로 못 연다)
    cmd += ["-g", str(cfg.fps)]
    cmd += ["-an", "-movflags", "+frag_keyframe+empty_moov+default_base_moof"]
    cmd += [str(out_path)]
    return cmd


_STAT_RE = {
    "frames": re.compile(r"frame=\s*(\d+)"),
    "duplicated": re.compile(r"dup=\s*(\d+)"),
    "dropped": re.compile(r"drop=\s*(\d+)"),
    "speed": re.compile(r"speed=\s*(\d+(?:\.\d+)?)x"),
    "time": re.compile(r"time=\s*(\d+):(\d+):(\d+(?:\.\d+)?)"),
}


def parse_ffmpeg_stats(log_text: str) -> dict[str, int]:
    """FFmpeg -stats 로그의 마지막 진행 줄에서 프레임 통계를 읽는다.

    돌려주는 값: frames(파일에 쓴 프레임), duplicated(복사해 채운 프레임),
    dropped(버린 프레임), duration_ms(영상 길이), speed_x1000(실시간 대비 속도×1000).
    진행 줄이 없으면 빈 dict.
    dup/drop 은 0 이면 FFmpeg 가 안 찍으므로 0 으로 둔다.
    """
    lines = [ln for ln in re.split(r"[\r\n]+", log_text) if "frame=" in ln]
    if not lines:
        return {}
    last = lines[-1]
    out: dict[str, int] = {}
    m = _STAT_RE["frames"].search(last)
    if m is None:
        return {}
    out["frames"] = int(m.group(1))
    for key in ("duplicated", "dropped"):
        m = _STAT_RE[key].search(last)
        out[key] = int(m.group(1)) if m else 0
    m = _STAT_RE["speed"].search(last)
    if m:
        out["speed_x1000"] = round(
            float(m.group(1)) * 1000
        )  # 실시간 대비 속도 (1000 = 1배)
    m = _STAT_RE["time"].search(last)
    if m:
        h, mi, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
        out["duration_ms"] = round((h * 3600 + mi * 60 + sec) * 1000)
    return out


class Process(Protocol):
    stdin: IO[bytes] | None

    def poll(self) -> int | None: ...
    def wait(self, timeout: float | None = None) -> int: ...
    def kill(self) -> None: ...


def _popen(cmd: list[str], log: IO[bytes]) -> Process:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows 에서 검은 창 안 띄움
    return subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=log,
        creationflags=flags,
    )


@dataclass
class FfmpegCapture:
    cfg: CaptureConfig
    out_path: Path
    log_path: Path
    clock_ms: Callable[[], int]
    ffmpeg: str | None = None
    popen: Callable[[list[str], IO[bytes]], Process] = _popen
    started_t_ms: int | None = None
    warnings: list[str] = field(default_factory=list)
    _proc: Process | None = None
    _log: IO[bytes] | None = None

    @property
    def capture_method(self) -> str:
        return "ffmpeg_ddagrab"

    def start(self) -> None:
        exe = self.ffmpeg or find_ffmpeg()
        if not exe:
            raise FileNotFoundError("ffmpeg not found (set CHRONOS_FFMPEG or PATH)")
        self._log = self.log_path.open("wb")
        self._proc = self.popen(build_command(exe, self.cfg, self.out_path), self._log)
        self.started_t_ms = self.clock_ms()
        self.warnings.append(
            "video_start_t_ms = FFmpeg 프로세스 시작 시각 (R3 실측 전)"
        )

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self, timeout_s: float = 30.0) -> dict[str, Any]:
        """정상 종료 시도 → 시간 넘으면 강제 종료. 결과 정보를 돌려준다."""
        info: dict[str, Any] = {"exit_code": None, "killed": False}
        if self._proc is None:
            return info
        try:
            if self._proc.poll() is None and self._proc.stdin:
                self._proc.stdin.write(b"q")
                self._proc.stdin.flush()
            info["exit_code"] = self._proc.wait(timeout=timeout_s)
        except (subprocess.TimeoutExpired, BrokenPipeError, OSError):
            self._proc.kill()
            info["killed"] = True
            self.warnings.append("FFmpeg 강제 종료: 영상 파일이 깨졌을 수 있음")
        finally:
            if self._log:
                self._log.close()
        if info["exit_code"] not in (0, None):
            self.warnings.append(f"FFmpeg 종료 코드 {info['exit_code']} (로그 확인)")
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        stats = parse_ffmpeg_stats(text)
        if stats:
            info["stats"] = stats
            speed = stats.get("speed_x1000")
            if speed is not None and speed < 950:
                self.warnings.append(
                    f"인코딩이 실시간보다 느림 (속도 {speed / 1000:.2f}배): fps·해상도를 낮추세요"
                )
        else:
            self.warnings.append("FFmpeg 프레임 통계를 읽지 못함 (실제 fps 미기록)")
        return info

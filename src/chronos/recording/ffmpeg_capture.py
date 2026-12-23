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
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-y"]
    cmd += ["-f", "lavfi", "-i", "ddagrab=" + ":".join(opts)]
    if cfg.encoder == "h264_nvenc":
        # ddagrab 은 GPU 메모리 프레임을 주고 nvenc 는 그대로 받을 수 있다
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", str(cfg.quality)]
    elif cfg.encoder == "h264_qsv":
        # qsv 는 bgra 를 못 받는 경우가 있어 nv12 로 바꿔 넘긴다
        cmd += ["-vf", "hwdownload,format=bgra,format=nv12", "-c:v", "h264_qsv"]
        cmd += ["-global_quality", str(cfg.quality)]
    elif cfg.encoder == "libx264":
        # CPU 인코딩: GPU 프레임을 내려받아야 한다 (부하 큼)
        cmd += ["-vf", "hwdownload,format=bgra,format=yuv420p"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(cfg.quality)]
    else:
        raise ValueError(f"unsupported encoder: {cfg.encoder}")
    cmd += ["-an", "-movflags", "+faststart", str(out_path)]
    return cmd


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

    def stop(self, timeout_s: float = 10.0) -> dict[str, Any]:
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
        return info

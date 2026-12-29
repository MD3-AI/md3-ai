"""FFmpeg 화면 녹화. Windows + FFmpeg 8.0 이상 (gfxcapture), ddagrab 만 쓸 때는 6.0 이상.

캡처 방식 두 가지:
- `wgc` (기본): Windows Graphics Capture(`gfxcapture`)로 **게임 창만** 찍는다. OBS 의 게임/창 캡처와 같은 방식.
- `ddagrab`: 데스크톱 복제(DDA)로 모니터 전체를 찍는다 (CAPTURE_OPTIONS.md 후보 A).
  내장 그래픽 PC 실측(rec_..._c682): 게임은 60~90fps 인데 DDA 로는 새 화면이 거의 안 들어와
  같은 프레임이 최대 2초씩 반복됐다(복사 프레임 54%, 실효 13.9fps).
  WGC 로 바꿔도 같은 끊김이 남았다(rec_..._6ad2). 심한 끊김은 GPU 사용률 합계가 96~100% 일 때만
  나왔고, FFmpeg 의 GPU 우선순위를 HIGH 로 올려도 나아지지 않았다. 즉 캡처 방식보다 GPU 여유가 문제다.
  WGC 가 시작하자마자 죽으면 **녹화를 멈춘다** (2026-12-24 사용자 결정: 롤 창만 녹화).
  모니터 전체로 바꾸면 알트탭한 다른 창(메신저·브라우저 등)이 찍히기 때문이다.
  `allow_monitor_fallback=True` 일 때만 ddagrab 으로 바꾼다.
- 게임 창 캡처는 다른 창이 게임 위를 덮어도 게임 창 내용만 찍는다. 게임이 최소화되면
  화면이 멈추거나 검게 나온다 (다른 창은 안 찍힘).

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
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Any, Protocol


@dataclass(frozen=True)
class CaptureConfig:
    fps: int = 60
    source: str = "wgc"  # "wgc" (게임 창, gfxcapture) | "ddagrab" (모니터 전체)
    window_exe: str = "League of Legends.exe"  # wgc 가 찾을 게임 실행 파일 (정규식)
    hwnd: int | None = None  # 창 번호로 고른 창 (window_exe 대신, 영상 창 녹화용)
    encoder: str = "h264_nvenc"  # GPU PC 시험 기준. 없으면 libx264
    output_idx: int = 0  # 몇 번째 모니터
    region: tuple[int, int, int, int] | None = (
        None  # x, y, 너비, 높이 (None = 모니터 전체)
    )
    draw_mouse: bool = True
    allow_monitor_fallback: bool = (
        False  # WGC 실패 시 모니터 전체 녹화 허용 (기본 금지)
    )
    quality: int = 23  # nvenc -cq / x264 -crf (낮을수록 고화질)


# 게임 부담이 적은 순서. NVIDIA 는 인코딩 전용 칩(NVENC)이라 게임과 안 싸운다.
# NVIDIA 가 없으면 CPU(x264)를 Intel 내장(qsv)보다 먼저 쓴다: 게임이 내장 그래픽을 꽉 쓰면
# qsv 는 밀린다. 내장 그래픽 PC(i5-12400 + UHD 730) 게임 중 실측: x264 27.9fps, qsv 5.2fps (12-23).
# 실제 한 판 확인 (12-23, 게임 창 캡처 + x264 30fps, 게임 프레임 제한 없음): 영상 실효 26.5fps,
# 버림 0, 최대 끊김 0.3초, 게임 fps 58~100 → 내장 그래픽 PC 기본으로 확정 (사용자 결정).
# CPU 가 약해 x264 가 밀리면 '인코딩이 실시간보다 느림' 경고가 남는다.
ENCODER_PREFERENCE = ("h264_nvenc", "libx264", "h264_qsv")


START_DELAY_WARNING = (
    "영상 시작 지연 미측정: video_start_t_ms 는 FFmpeg 를 켠 시각이라 "
    "영상 0초와 0.5~7초 어긋날 수 있음"
)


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
    cmd += ["-c:v", encoder]
    if encoder == "h264_qsv":
        cmd += [
            "-low_power",
            "1",
        ]  # 실제 녹화와 같은 조건. 안 되는 PC 는 libx264 로 넘어간다
    cmd += ["-f", "null", "-"]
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
    """이 PC 에서 되는 인코더 중 게임 부담이 가장 적은 것 (NVIDIA → CPU → Intel 순)."""
    for enc in candidates:
        if encoder_works(ffmpeg, enc):
            return enc
    return None


def _source_filter(cfg: CaptureConfig) -> str:
    if cfg.source == "wgc" and cfg.hwnd is not None:
        # 사람이 고른 창. 크기가 홀수면 H.264 로 못 만들어 짝수로 내리고(-2),
        # 녹화 중 창 크기가 바뀌면 처음 크기에 비율을 지켜 맞춘다.
        return ":".join(
            [
                f"gfxcapture=hwnd={cfg.hwnd}",
                f"max_framerate={cfg.fps}",
                f"capture_cursor={int(cfg.draw_mouse)}",
                "width=-2:height=-2:resize_mode=scale_aspect",
            ]
        )
    if cfg.source == "wgc":
        # 게임 창 전체 (region 은 쓰지 않는다: 전체 화면 게임이면 모니터 영역과 같다)
        return ":".join(
            [
                "gfxcapture=window_exe=" + cfg.window_exe,
                f"max_framerate={cfg.fps}",
                f"capture_cursor={int(cfg.draw_mouse)}",
            ]
        )
    if cfg.source == "ddagrab":
        opts = [
            f"output_idx={cfg.output_idx}",
            f"framerate={cfg.fps}",
            f"draw_mouse={int(cfg.draw_mouse)}",
        ]
        if cfg.region is not None:
            x, y, w, h = cfg.region
            opts += [f"offset_x={x}", f"offset_y={y}", f"video_size={w}x{h}"]
        return "ddagrab=" + ":".join(opts)
    raise ValueError(f"unsupported source: {cfg.source}")


def build_command(ffmpeg: str, cfg: CaptureConfig, out_path: Path) -> list[str]:
    """FFmpeg 명령어 목록. 실행하지 않고 만들기만 한다 (테스트 가능)."""
    # -stats: 끝난 뒤 로그에서 실제 프레임 수·채운(dup)·버린(drop) 수를 읽기 위해 남긴다
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-stats", "-y"]
    # 두 방식 모두 GPU 메모리(d3d11) 프레임을 주므로 아래 인코더 설정은 같다
    cmd += ["-f", "lavfi", "-i", _source_filter(cfg)]
    if cfg.encoder == "h264_nvenc":
        # ddagrab 은 GPU 메모리 프레임을 주고 nvenc 는 그대로 받을 수 있다
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", str(cfg.quality)]
    elif cfg.encoder == "h264_qsv":
        # 프레임을 GPU 안에서 그대로 넘기고(hwmap) 저전력(고정 회로) 인코더로 압축한다.
        # 게임과 녹화가 GPU 하나를 나눠 쓰므로, 녹화가 3D 유닛을 덜 쓸수록 프레임이 덜 빠진다.
        # UHD 730, 게임 중 10초씩 2회 (12-23): FFmpeg 3D 사용률은 이 방식 6%, hwdownload 19%,
        # hwdownload+저전력 10%. 저전력 없이 hwmap 만 쓰면 GPU 가 꽉 찰 때 크게 끊긴다 (실효 9~18fps).
        # 대신 파일은 저전력을 끈 것보다 약 1.8배 크다.
        cmd += ["-vf", "hwmap=derive_device=qsv,format=qsv", "-c:v", "h264_qsv"]
        # B-프레임 끔: 켜면 타임스탬프가 꼬인다 (Non-monotonic DTS 경고 358번, rec_..._564d)
        cmd += ["-preset", "veryfast", "-bf", "0", "-low_power", "1"]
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
    if cfg.hwnd is not None:
        # 멈춘 화면에서는 강제 종료하게 되므로(window_capture 참고) 모아 두지 않고 바로 디스크에 쓴다
        cmd += ["-flush_packets", "1"]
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


_JOB: Any = None


def _kill_with_parent(proc: subprocess.Popen) -> None:
    """Windows: 이 프로세스(녹화기)가 어떻게 죽든 FFmpeg 도 같이 죽게 묶는다 (Job Object).

    녹화기가 강제 종료되면 FFmpeg 가 고아로 남아 계속 녹화하던 문제를 막는다.
    Job 핸들은 일부러 닫지 않는다: 녹화기 프로세스가 끝날 때 OS 가 닫고, 그때 FFmpeg 를 끝낸다.
    """
    global _JOB
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    if _JOB is None:

        class Basic(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("Basic", Basic),
                ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32.CreateJobObjectW.restype = wintypes.HANDLE
        job = k32.CreateJobObjectW(None, None)
        info = Extended()
        info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = k32.SetInformationJobObject(
            wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info)
        )
        if not job or not ok:
            return  # 못 묶어도 녹화는 계속 (최악이면 예전처럼 고아가 남을 뿐)
        _JOB = job
    k32.AssignProcessToJobObject(
        wintypes.HANDLE(_JOB),
        wintypes.HANDLE(int(proc._handle)),  # type: ignore[attr-defined]
    )


def _popen(cmd: list[str], log: IO[bytes]) -> Process:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows 에서 검은 창 안 띄움
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=log,
        creationflags=flags,
    )
    _kill_with_parent(proc)
    return proc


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
    startup_check_s: float = 2.0  # wgc 가 이 시간 안에 죽으면 시작 실패로 본다
    sleep: Callable[[float], None] = time.sleep
    _proc: Process | None = None
    _log: IO[bytes] | None = None

    @property
    def capture_method(self) -> str:
        return "ffmpeg_gfxcapture" if self.cfg.source == "wgc" else "ffmpeg_ddagrab"

    def start(self) -> None:
        exe = self.ffmpeg or find_ffmpeg()
        if not exe:
            raise FileNotFoundError("ffmpeg not found (set CHRONOS_FFMPEG or PATH)")
        self._log = self.log_path.open("wb")
        self._proc = self.popen(build_command(exe, self.cfg, self.out_path), self._log)
        self.started_t_ms = self.clock_ms()
        if self.cfg.source == "wgc":
            # 창을 못 찾거나 WGC 를 못 쓰는 PC 면 FFmpeg 가 곧바로 끝난다
            self.sleep(self.startup_check_s)
            if self._proc.poll() is not None:
                self._log.close()
                if self.cfg.hwnd is not None:  # 고른 창 말고는 절대 찍지 않는다
                    raise RuntimeError(
                        "고른 창을 녹화하지 못함: 창이 닫혔거나 이 PC 가 창 캡처(WGC)를 "
                        "못 씀 (ffmpeg.log 확인)"
                    )
                if not self.cfg.allow_monitor_fallback:
                    raise RuntimeError(
                        "게임 창 캡처(WGC) 시작 실패: 롤 창이 없거나 이 PC 가 WGC 를 못 씀. "
                        "다른 창이 찍히지 않도록 모니터 전체 녹화로 바꾸지 않음 "
                        "(ffmpeg.log 확인, 허용하려면 allow_monitor_fallback=True)"
                    )
                self.warnings.append(
                    "WGC(게임 창) 캡처 시작 실패 → ddagrab(모니터 전체)로 전환. 끊김이 생길 수 있음"
                )
                self.cfg = replace(self.cfg, source="ddagrab")
                self._log = self.log_path.open("ab")
                self._proc = self.popen(
                    build_command(exe, self.cfg, self.out_path), self._log
                )
                self.started_t_ms = self.clock_ms()
        # 영상 0초는 이보다 늦다. 종료 때 화면 게임 시계로 재면 core 가 이 경고를 지운다.
        self.warnings.append(START_DELAY_WARNING)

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

"""게임이 아닌 창(동영상 재생 창 등) 하나를 골라 녹화한다. 기본 기능이 아니라 사람이 고를 때만 쓴다.

게임 녹화(`RecordingSession`)와 일부러 나눠 둔다:
- 저장 위치: `<artifact_root>/window_recordings/win_.../` (video.mp4, info.json, ffmpeg.log)
- 세션 목록·분석·학습 데이터 만들기는 `recordings/rec_*` 만 읽으므로 이 영상이 섞이지 않는다.
- 입력(마우스·키)·게임 이벤트는 기록하지 않고, 소리도 녹음하지 않는다.
- 창 제목에는 개인정보(메일 주소 등)가 들어갈 수 있어 파일과 로그에 남기지 않는다.

고른 창 하나만 찍는다. 창을 못 찍으면 모니터 전체로 바꾸지 않고 실패로 끝낸다.
"""

from __future__ import annotations

import json
import secrets
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chronos.recording.core import Capture
from chronos.recording.ffmpeg_capture import START_DELAY_WARNING
from chronos.recording.video_stats import VideoStats, measure

WINDOW_DIR = "window_recordings"
INFO_FILE = "info.json"
VIDEO_FILE = "video.mp4"
GAME_EXE = "league of legends.exe"
# 화면이 멈춰 있으면(일시정지·최소화) 새 그림이 안 와서 FFmpeg 가 'q' 를 받아도 끝나지 않는다
# (2026-12-29 실측: 30초 넘게 대기). 이만큼만 기다리고 강제 종료한 뒤 저장된 데까지 살린다.
STOP_WAIT_S = 8.0
MIN_WIDTH, MIN_HEIGHT = 200, 150  # 이보다 작은 창(알림·도구)은 목록에서 뺀다


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int  # Windows 창 번호
    title: str  # 화면에 보여 줄 때만 쓴다 (저장 안 함)
    exe: str
    minimized: bool = False  # 최소화된 창은 그림이 안 나와 녹화할 수 없다


def list_windows() -> list[WindowInfo]:
    """지금 열린 창 목록. 게임 창은 뺀다 (게임은 게임 녹화·리플레이 녹화로 찍는다)."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    kernel32 = ctypes.WinDLL("kernel32")
    dwmapi = ctypes.WinDLL("dwmapi")
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    # 64비트 핸들이 잘리지 않게 인자 형식을 적는다
    user32.EnumWindows.argtypes = [proc_type, wintypes.LPARAM]
    for fn in (user32.IsWindowVisible, user32.IsIconic):
        fn.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    found: list[WindowInfo] = []

    def exe_name(hwnd: int) -> str:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # 이름만 읽는 권한
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
            return buf.value.rsplit("\\", 1)[-1] if ok else ""
        finally:
            kernel32.CloseHandle(h)

    @proc_type
    def each(hwnd: int, _lp: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title, 512)
        if not title.value.strip():
            return True
        if user32.GetWindowLongW(hwnd, -20) & 0x80:  # 도구 창 (작업 표시줄에 없음)
            return True
        cloaked = wintypes.DWORD()  # 다른 가상 데스크톱 등에 숨은 창
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:
            return True
        minimized = bool(user32.IsIconic(hwnd))
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        small = (
            rect.right - rect.left < MIN_WIDTH or rect.bottom - rect.top < MIN_HEIGHT
        )
        if small and not minimized:  # 최소화된 창은 크기가 작게 나온다
            return True
        exe = exe_name(hwnd)
        # 바탕 화면(explorer 의 Program Manager)은 모니터 전체를 찍는 셈이라 뺀다
        if exe.lower() == GAME_EXE or title.value == "Program Manager":
            return True
        found.append(WindowInfo(int(hwnd), title.value, exe, minimized))
        return True

    user32.EnumWindows(each, 0)
    return found


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


class WindowRecorder:
    """창 하나 녹화의 시작·종료·저장. 여러 스레드(화면, 감시)에서 불러도 된다."""

    def __init__(
        self,
        root: Path,
        make_capture: Callable[
            [WindowInfo, Path, Path, Callable[[], int]], tuple[Capture, dict[str, Any]]
        ],
        *,
        windows: Callable[[], list[WindowInfo]] = list_windows,
        log: Callable[[str, str], None] = lambda msg, level: None,
        clock: Callable[[], float] = time.monotonic,
        measure_video: Callable[[Path], VideoStats | None] = measure,
    ) -> None:
        self.base = root / WINDOW_DIR
        self.make_capture = make_capture
        self.windows = windows
        self.log = log
        self.clock = clock
        self.measure_video = measure_video
        self.last: dict[str, Any] | None = None  # 마지막 녹화 결과 (화면 표시용)
        self._cap: Capture | None = None
        self._window: WindowInfo | None = None
        self._dir: Path | None = None
        self._info: dict[str, Any] = {}
        self._t0 = 0.0
        self._limit_s: float | None = None
        self._lock = threading.RLock()

    @property
    def running(self) -> bool:
        return self._cap is not None

    def _elapsed_ms(self) -> int:
        return round((self.clock() - self._t0) * 1000)

    def _write_info(self) -> None:
        assert self._dir is not None
        tmp = self._dir / (INFO_FILE + ".tmp")
        tmp.write_text(
            json.dumps(self._info, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self._dir / INFO_FILE)

    def start(self, hwnd: int, minutes: float | None = None) -> str:
        with self._lock:
            if self.running:
                raise RuntimeError("이미 영상 창을 녹화 중입니다")
            # 목록에 있는 창만 받는다 (게임 창·이미 닫힌 창은 거절)
            win = next((w for w in self.windows() if w.hwnd == hwnd), None)
            if win is None:
                raise RuntimeError("그 창을 찾지 못했습니다. 목록을 새로고침하세요")
            if win.minimized:
                raise RuntimeError("최소화된 창입니다. 창을 띄운 뒤 다시 시작하세요")
            rec_id = f"win_{datetime.now(UTC):%Y%m%dT%H%M%S}_{secrets.token_hex(2)}"
            self._dir = self.base / rec_id
            self._dir.mkdir(parents=True)
            self._t0 = self.clock()
            cap, video = self.make_capture(
                win,
                self._dir / VIDEO_FILE,
                self._dir / "ffmpeg.log",
                self._elapsed_ms,
            )
            self._info = {
                "kind": "window_recording",  # 게임 세션이 아님
                "id": rec_id,
                "status": "recording",
                "app": win.exe,
                "started_at_utc": _now(),
                "video": {"file": VIDEO_FILE, "audio": False, **video},
                "data_policy": {
                    "rights": "unconfirmed",
                    "use_for_training": False,
                    "use_as_evidence": False,
                    "note": "외부 영상일 수 있음. 권리 확인 전 학습·판단 근거·공유 금지",
                },
            }
            self._write_info()
            try:
                cap.start()
            except Exception as e:
                self._info |= {"status": "failed", "error": str(e)}
                self._write_info()
                raise
            self._cap, self._window = cap, win
            self._limit_s = None if minutes is None else minutes * 60
            self.log(f"영상 창 녹화 시작: {rec_id} ({win.exe})", "info")
            return rec_id

    def stop(self, reason: str = "사용자가 종료") -> dict[str, Any] | None:
        """녹화를 끝내고 저장한다. 녹화 중이 아니면 None."""
        with self._lock:
            if self._cap is None or self._dir is None:
                return None
            elapsed = self._elapsed_ms()
            cap = self._cap
            try:
                info = cap.stop(STOP_WAIT_S)
            finally:
                self._cap = self._window = None
            stats = info.get("stats") or {}
            video = self._dir / VIDEO_FILE
            size = video.stat().st_size if video.is_file() else 0
            ok = size > 0 and not info.get("killed") and info.get("exit_code") == 0
            warnings = [w for w in cap.warnings if w != START_DELAY_WARNING]
            if info.get("killed") and size > 0:
                # 강제 종료했어도 조각 mp4 라 대부분 읽힌다. 실제로 읽어 보고 판단한다.
                saved = self.measure_video(video)
                if saved is not None:
                    ok = True
                    stats = {"duration_ms": saved.duration_ms, "frames": saved.frames}
                    warnings = [
                        "화면이 멈춘 상태에서 끝남: 끝의 1~2초와 멈춰 있던 부분은 영상에 없음"
                    ]
            self._info |= {
                "status": "completed" if ok else "incomplete",
                "ended_at_utc": _now(),
                "stop_reason": reason,
                "warnings": warnings,
            }
            self._info["video"] |= {
                "size_bytes": size,
                "duration_ms": stats.get("duration_ms", elapsed),
                "frames": stats.get("frames"),
            }
            self._write_info()
            self.last = {
                "id": self._info["id"],
                "status": self._info["status"],
                "duration_ms": self._info["video"]["duration_ms"],
                "size_bytes": size,
                "reason": reason,
                "warnings": warnings,
            }
            self.log(
                f"영상 창 녹화 종료: {self._info['id']} ({self._info['status']}, {reason})",
                "info" if ok else "warn",
            )
            return self.last

    def tick(self) -> None:
        """1초마다: 정한 길이가 됐거나 창이 닫혔으면 저장하고 끝낸다."""
        if not self.running:
            return
        with self._lock:
            if self._cap is None:
                return
            if not getattr(self._cap, "alive", lambda: True)():
                self.stop("창이 닫혔거나 캡처가 멈춤")
            elif self._limit_s is not None and self._elapsed_ms() >= (
                self._limit_s * 1000
            ):
                self.stop("정한 길이가 됨")

    def status(self) -> dict[str, Any]:
        win = self._window
        return {
            "running": self.running,
            "id": self._info.get("id") if self.running else None,
            "title": win.title if win else None,
            "elapsed_ms": self._elapsed_ms() if self.running else None,
            "limit_ms": self._limit_s * 1000
            if self.running and self._limit_s is not None
            else None,
            "last": self.last,
        }

    def recover(self) -> list[str]:
        """강제 종료로 '녹화 중'에 멈춘 기록을 '불완전'으로 정리한다."""
        fixed = []
        for f in self.base.glob(f"win_*/{INFO_FILE}"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if data.get("status") == "recording":
                data["status"] = "incomplete"
                f.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                fixed.append(f.parent.name)
        return fixed

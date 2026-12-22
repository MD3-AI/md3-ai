"""녹화 코어: 화면 녹화 + 입력 기록 + Live Client 기록을 한 세션으로 묶는다.

GUI 와 분리했다. 개발용 GUI·명령줄 스크립트는 이 클래스를 켜고 끄기만 한다.

흐름:
1. start(): 세션 폴더 만들기 → session.json(status=recording) → FFmpeg 시작
   → 입력 폴링(200Hz)·Live Client(1Hz) 스레드 시작
2. stop(): 스레드 멈춤 → FFmpeg 정상 종료 → 해시 계산 → session.json 최종본

모든 시각은 하나의 단조 시계(`t_ms`, 세션 시작 = 0)를 쓴다.
화면·입력·API 부분은 바꿔 끼울 수 있어 테스트는 가짜 부품으로 한다.
"""

from __future__ import annotations

import hashlib
import json
import platform
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Protocol

from chronos.recording.inputs import InputPoller, InputSource
from chronos.recording.live_client import LiveClientPoller
from chronos.recording.session_format import (
    CLOCK_FILE,
    DEFAULT_KEYS_ALLOWLIST,
    FORMAT_VERSION,
    GAME_EVENTS_FILE,
    INPUTS_FILE,
    SESSION_FILE,
    VIDEO_FILE,
    RecordingSession,
    sha256_file,
)

RECORDER_VERSION = "0.1.0-prototype"


class MonotonicClock:
    """세션 시작 = 0 인 밀리초 시계. 벽시계(시스템 시각)가 바뀌어도 영향 없음."""

    def __init__(self) -> None:
        self._start = time.monotonic_ns()

    def __call__(self) -> int:
        return (time.monotonic_ns() - self._start) // 1_000_000


class Capture(Protocol):
    """화면 녹화 부품이 갖춰야 할 것 (FfmpegCapture 또는 테스트용 가짜)."""

    started_t_ms: int | None
    warnings: list[str]

    @property
    def capture_method(self) -> str: ...
    def start(self) -> None: ...
    def stop(self, timeout_s: float = 10.0) -> dict[str, Any]: ...


@dataclass(frozen=True)
class RecorderConfig:
    width: int = 1920
    height: int = 1080
    region_x: int = 0
    region_y: int = 0
    fps: int = 60
    encoder: str = "h264_nvenc"
    output_idx: int = 0
    inputs_enabled: bool = True
    input_poll_hz: float = 200.0
    game_events_enabled: bool = True
    live_poll_hz: float = 1.0
    keys_allowlist: tuple[str, ...] = DEFAULT_KEYS_ALLOWLIST

    @property
    def region(self) -> tuple[int, int, int, int]:
        return (self.region_x, self.region_y, self.width, self.height)

    def config_hash(self) -> str:
        raw = json.dumps(asdict(self), sort_keys=True).encode()
        return "sha256:" + hashlib.sha256(raw).hexdigest()


class JsonlWriter:
    """한 줄 쓰고 바로 flush → 녹화가 갑자기 끊겨도 앞부분은 남는다."""

    def __init__(self, path: Path) -> None:
        self._f: IO[str] = path.open("a", encoding="utf-8")
        self._lock = threading.Lock()
        self.count = 0

    def __call__(self, row: dict[str, Any]) -> None:
        with self._lock:
            self._f.write(json.dumps(row, ensure_ascii=False) + "\n")
            self._f.flush()
            self.count += 1

    def close(self) -> None:
        with self._lock:
            self._f.close()


def new_session_id(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return f"rec_{now:%Y%m%dT%H%M%S}_{secrets.token_hex(2)}"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class RecordingCore:
    artifact_root: Path
    config: RecorderConfig
    capture_factory: Callable[[Path, Path, Callable[[], int]], Capture]
    input_source: InputSource | None = None
    live_fetch: Callable[[], dict[str, Any] | None] | None = None
    clock: Callable[[], int] = field(default_factory=MonotonicClock)
    session_id: str = field(default_factory=new_session_id)
    utc_now: Callable[[], str] = _utc_now

    def __post_init__(self) -> None:
        self.rel_dir = f"recordings/{self.session_id}"
        self.session_dir = self.artifact_root / self.rel_dir
        self.warnings: list[str] = []
        self.gaps: list[dict[str, Any]] = []
        self._open_gaps: dict[str, int] = {}
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._writers: list[JsonlWriter] = []
        self.capture: Capture | None = None
        self.input_poller: InputPoller | None = None
        self.live_poller: LiveClientPoller | None = None
        self.started_at_utc = ""
        self._gap_lock = threading.Lock()

    # ---- 빈 구간(gap) 기록

    def _gap(self, kind: str, t: int, opened: bool) -> None:
        with self._gap_lock:
            if opened and kind not in self._open_gaps:
                self._open_gaps[kind] = t
            elif not opened and kind in self._open_gaps:
                start = self._open_gaps.pop(kind)
                self.gaps.append({"kind": kind, "start_t_ms": start, "end_t_ms": t})

    def _close_gaps(self, t: int) -> None:
        for kind in list(self._open_gaps):
            self._gap(kind, t, opened=False)
        self.gaps.sort(key=lambda g: g["start_t_ms"])

    # ---- session.json

    def _session_dict(self, status: str, **video_extra: Any) -> dict[str, Any]:
        c, rel = self.config, self.rel_dir
        team = self.live_poller.player_team if self.live_poller else None
        return {
            "schema_version": FORMAT_VERSION,
            "session_id": self.session_id,
            "status": status,
            "recorder_version": RECORDER_VERSION,
            "config_hash": c.config_hash(),
            "started_at_utc": self.started_at_utc,
            "ended_at_utc": video_extra.pop("ended_at_utc", None),
            "capture_mode": "pov_recording",
            "game": {
                "player_team": team,
                "resolved_by": "live_client_active_player" if team else None,
            },
            "video": {
                "relative_path": f"{rel}/{VIDEO_FILE}",
                "capture_method": self.capture.capture_method
                if self.capture
                else "none",
                "encoder": c.encoder,
                "width": c.width,
                "height": c.height,
                "fps": float(c.fps),
                "capture_region_px": list(c.region),
                "video_start_t_ms": (
                    self.capture.started_t_ms if self.capture else None
                )
                or 0,
                **video_extra,
            },
            "inputs": {
                "enabled": c.inputs_enabled,
                "relative_path": f"{rel}/{INPUTS_FILE}" if c.inputs_enabled else None,
                "method": "polling",
                "poll_hz": c.input_poll_hz,
                "keys_allowlist": list(c.keys_allowlist),
            },
            "game_events": {
                "enabled": c.game_events_enabled,
                "relative_path": f"{rel}/{GAME_EVENTS_FILE}"
                if c.game_events_enabled
                else None,
                "poll_hz": c.live_poll_hz,
                "dropped_fields": [
                    "riotId",
                    "riotIdGameName",
                    "riotIdTagLine",
                    "summonerName",
                ],
            },
            "sync": {
                "relative_path": f"{rel}/{CLOCK_FILE}",
                "status": "unaligned",  # 종료 후 처리 단계에서 맞춘다
            },
            # 사용자 이름·컴퓨터 이름은 넣지 않는다
            "environment": {"os": platform.system(), "os_release": platform.release()},
            "data_policy": {"note": "학습 허용(C6/C7) 합의 전"},
            "gaps": self.gaps,
            "warnings": self.warnings + (self.capture.warnings if self.capture else []),
        }

    def _write_session(self, data: dict[str, Any]) -> RecordingSession:
        session = RecordingSession.from_dict(data)  # 형식 검사 후 저장
        tmp = self.session_dir / (SESSION_FILE + ".tmp")
        tmp.write_text(
            json.dumps(session.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.session_dir / SESSION_FILE)  # 반쯤 쓴 파일이 남지 않게
        return session

    # ---- 시작·종료

    def _loop(self, name: str, hz: float, step: Callable[[], None]) -> None:
        interval = 1.0 / hz
        failed = False
        while not self._stop.wait(interval):
            try:
                step()
            except Exception as e:  # noqa: BLE001 — 녹화를 멈추지 않고 경고만 남긴다
                if not failed:
                    self.warnings.append(f"{name} 오류: {type(e).__name__}: {e}")
                    failed = True

    def start(self, *, threaded: bool = True) -> Path:
        self.session_dir.mkdir(parents=True, exist_ok=False)
        self.started_at_utc = self.utc_now()
        c = self.config

        clock_writer = JsonlWriter(self.session_dir / CLOCK_FILE)
        self._writers.append(clock_writer)

        if c.inputs_enabled:
            if self.input_source is None:
                raise ValueError("inputs enabled but no input_source")
            w = JsonlWriter(self.session_dir / INPUTS_FILE)
            self._writers.append(w)
            self.input_poller = InputPoller(
                source=self.input_source,
                clock_ms=self.clock,
                emit=w,
                region=c.region,
                keys_allowlist=frozenset(c.keys_allowlist),
                on_focus_change=lambda t, fg: self._gap("focus_lost", t, opened=not fg),
            )
        if c.game_events_enabled:
            if self.live_fetch is None:
                raise ValueError("game_events enabled but no live_fetch")
            w = JsonlWriter(self.session_dir / GAME_EVENTS_FILE)
            self._writers.append(w)
            self.live_poller = LiveClientPoller(
                fetch=self.live_fetch,
                clock_ms=self.clock,
                emit_event=w,
                emit_clock=clock_writer,
                video_start_t_ms=lambda: (
                    self.capture.started_t_ms if self.capture else None
                ),
                on_availability=lambda t, ok: self._gap(
                    "live_client_unavailable", t, opened=not ok
                ),
            )

        self.capture = self.capture_factory(
            self.session_dir / VIDEO_FILE, self.session_dir / "ffmpeg.log", self.clock
        )
        self.capture.start()
        self._write_session(self._session_dict("recording"))

        if threaded:
            for name, hz, poller in (
                ("inputs", c.input_poll_hz, self.input_poller),
                ("live_client", c.live_poll_hz, self.live_poller),
            ):
                if poller is not None:
                    th = threading.Thread(
                        target=self._loop,
                        args=(name, hz, poller.poll_once),
                        daemon=True,
                    )
                    th.start()
                    self._threads.append(th)
        return self.session_dir

    def stop(self, *, aborted: bool = False) -> RecordingSession:
        self._stop.set()
        for th in self._threads:
            th.join(timeout=5)
        end_t = self.clock()
        info = self.capture.stop() if self.capture else {"killed": True}
        for w in self._writers:
            w.close()
        self._close_gaps(end_t)

        video = self.session_dir / VIDEO_FILE
        extra: dict[str, Any] = {"ended_at_utc": self.utc_now()}
        start = (self.capture.started_t_ms if self.capture else None) or 0
        if video.is_file() and not info.get("killed"):
            extra["sha256"] = sha256_file(video)
            extra["duration_ms"] = max(0, end_t - start)  # 추정 (ffprobe 확인은 후속)
            status = "aborted" if aborted else "completed"
        else:
            self.warnings.append("영상 파일 없음 또는 강제 종료")
            status = "incomplete"
        return self._write_session(self._session_dict(status, **extra))

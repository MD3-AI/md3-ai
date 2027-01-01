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
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Protocol

from chronos.recording.ffmpeg_capture import START_DELAY_WARNING
from chronos.recording.game_audio import add_sound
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
from chronos.recording.timeline import SessionTimeline, delay_warnings, measure_delay

RECORDER_VERSION = "0.1.0-prototype"
SOUND_FILE = "game_sound.wav"  # 녹화 중에만 있다. 끝나면 영상에 붙이고 지운다


def video_stats(stats: dict[str, int]) -> dict[str, Any]:
    """FFmpeg 통계 → session.json video 칸. 통계가 있으면 길이도 FFmpeg 값으로 바꾼다."""
    if "frames" not in stats:
        return {}
    out: dict[str, Any] = {
        "frames": stats["frames"],
        "duplicated_frames": stats.get("duplicated", 0),
        "dropped_frames": stats.get("dropped", 0),
    }
    dur = stats.get("duration_ms")
    if dur:
        out["duration_ms"] = dur
        fresh = max(0, stats["frames"] - out["duplicated_frames"])
        out["effective_fps"] = round(fresh / (dur / 1000), 2)
    return out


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
    def stop(self, timeout_s: float = 30.0) -> dict[str, Any]: ...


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
    game_audio_enabled: bool = True  # 게임 소리만. 마이크·통화·음악은 담지 않는다
    hud_clock_sync: bool = True  # 종료 때 화면 게임 시계로 영상 시작 지연 재기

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
    # (저장 위치, 시계) → 소리 녹음. 없으면 소리 없이 녹화한다
    audio_factory: Callable[[Path, Callable[[], int]], Any] | None = None
    join_sound: Callable[[str, Path, Path, int], None] = add_sound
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
        self.audio: Any = None
        self.input_poller: InputPoller | None = None
        self.live_poller: LiveClientPoller | None = None
        self.started_at_utc = ""
        self._gap_lock = threading.Lock()
        self._counters: dict[str, JsonlWriter] = {}
        # 관제 화면용 최근 기록 (메모리만, 파일에 따로 쓰지 않음)
        self.recent_inputs: deque[dict[str, Any]] = deque(maxlen=600)
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=50)
        self.final_stats: dict[str, Any] | None = None  # stop() 뒤 채움
        self._sync_fields: dict[str, Any] = {}  # stop() 때 시간 맞추기 결과

    @staticmethod
    def _tee(
        writer: Callable[[dict[str, Any]], None],
        buf: deque[dict[str, Any]],
        keep: Callable[[dict[str, Any]], bool],
    ) -> Callable[[dict[str, Any]], None]:
        """파일에 쓰면서, 조건에 맞는 줄은 화면용 버퍼에도 넣는다."""

        def emit(row: dict[str, Any]) -> None:
            writer(row)
            if keep(row):
                buf.append(row)

        return emit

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
                "status": "unaligned",  # 녹화 중. 종료 때 timeline 으로 채운다
                **self._sync_fields,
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
        self._counters["clock"] = clock_writer

        if c.inputs_enabled:
            if self.input_source is None:
                raise ValueError("inputs enabled but no input_source")
            w = JsonlWriter(self.session_dir / INPUTS_FILE)
            self._writers.append(w)
            self._counters["inputs"] = w
            self.input_poller = InputPoller(
                source=self.input_source,
                clock_ms=self.clock,
                emit=self._tee(w, self.recent_inputs, lambda r: r["type"] != "focus"),
                region=c.region,
                keys_allowlist=frozenset(c.keys_allowlist),
                on_focus_change=lambda t, fg: self._gap("focus_lost", t, opened=not fg),
            )
        if c.game_events_enabled:
            if self.live_fetch is None:
                raise ValueError("game_events enabled but no live_fetch")
            w = JsonlWriter(self.session_dir / GAME_EVENTS_FILE)
            self._writers.append(w)
            self._counters["game_events"] = w
            self.live_poller = LiveClientPoller(
                fetch=self.live_fetch,
                clock_ms=self.clock,
                emit_event=self._tee(
                    w, self.recent_events, lambda r: r["kind"] == "event"
                ),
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
        if self.audio_factory and c.game_audio_enabled:
            self.audio = self.audio_factory(self.session_dir / SOUND_FILE, self.clock)
            self.audio.start()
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

    def live_stats(self) -> dict[str, Any]:
        """녹화 중 화면에 보여줄 숫자 (GUI 용). 파일을 다시 읽지 않고 메모리 값만 쓴다."""
        lp = self.live_poller
        return {
            "elapsed_ms": self.clock(),
            "inputs": self._counters["inputs"].count
            if "inputs" in self._counters
            else None,
            "game_events": self._counters["game_events"].count
            if "game_events" in self._counters
            else None,
            "clock_anchors": self._counters["clock"].count
            if "clock" in self._counters
            else 0,
            "game_time_ms": lp.last_game_time_ms if lp else None,
            "player_team": lp.player_team if lp else None,
            "player_champion": lp.player_champion if lp else None,
            "foreground": self.input_poller._foreground if self.input_poller else None,
            "gaps": len(self.gaps) + len(self._open_gaps),
            "warnings": len(self.warnings)
            + (len(self.capture.warnings) if self.capture else 0),
            "capture_alive": getattr(self.capture, "alive", lambda: True)(),
        }

    def _join_sound(self, video: Path, video_zero_t_ms: float, *, usable: bool) -> bool:
        """녹음한 게임 소리를 영상에 붙인다. 실패하면 소리 없는 영상을 그대로 둔다."""
        audio = self.audio
        if audio is None:
            return False
        sound = self.session_dir / SOUND_FILE
        try:
            if audio.error:
                self.warnings.append(
                    f"게임 소리 녹음이 안 됐거나 중간에 끊김: {audio.error}"
                )
            if audio.started_t_ms is None or not sound.is_file():
                return False
            if not audio.heard:
                self.warnings.append("게임 소리가 들리지 않음 (게임 소리 꺼짐 가능)")
                return False
            if not usable:
                return False
            from chronos.recording.ffmpeg_capture import find_ffmpeg

            ffmpeg = find_ffmpeg()
            if ffmpeg is None:
                raise OSError("FFmpeg 없음")
            self.join_sound(
                ffmpeg, video, sound, round(audio.started_t_ms - video_zero_t_ms)
            )
            return True
        except Exception as e:  # noqa: BLE001 - 소리 때문에 영상 저장을 망치지 않는다
            self.warnings.append(f"게임 소리를 영상에 붙이지 못함: {type(e).__name__}")
            return False
        finally:
            if usable:
                try:
                    sound.unlink(missing_ok=True)
                except OSError:
                    pass

    def stop(self, *, aborted: bool = False) -> RecordingSession:
        self._stop.set()
        for th in self._threads:
            th.join(timeout=5)
        end_t = self.clock()
        info = self.capture.stop() if self.capture else {"killed": True}
        if self.audio is not None:
            self.audio.stop()
        for w in self._writers:
            w.close()
        self._close_gaps(end_t)

        video = self.session_dir / VIDEO_FILE
        extra: dict[str, Any] = {"ended_at_utc": self.utc_now()}
        start = (self.capture.started_t_ms if self.capture else None) or 0
        if video.is_file() and not info.get("killed"):
            extra["duration_ms"] = max(0, end_t - start)  # 추정: 프로세스 시작~종료
            extra.update(video_stats(info.get("stats") or {}))
            status = "aborted" if aborted else "completed"
        else:
            self.warnings.append("영상 파일 없음 또는 강제 종료")
            if video.is_file():
                self.warnings.append(
                    "조각 mp4 라 끊기기 전(마지막 1초 정도 제외)까지는 재생 가능"
                )
            status = "incomplete"
        # 시간 맞추기: 게임 시각 ↔ 영상 시각 차이를 계산해 sync 칸에 넣는다
        delay, delay_source, hud = None, None, None
        if status != "incomplete" and self.config.hud_clock_sync:
            # 영상 0초가 FFmpeg 시작보다 늦은 정도를 화면 게임 시계로 잰다 (수 초 걸림)
            try:
                delay, delay_source, hud = measure_delay(self.session_dir, video, start)
            except Exception as e:  # noqa: BLE001 - 재기 실패해도 녹화 저장은 해야 함
                hud = {"note": f"오류 {type(e).__name__}", "checks": []}
        if self._join_sound(video, start + (delay or 0), usable=status != "incomplete"):
            extra["audio"] = "game"
        if status != "incomplete":
            extra["sha256"] = sha256_file(video)  # 소리를 붙인 뒤의 파일로 계산한다
        tl = SessionTimeline.from_files(
            self.session_dir, start, video_delay_ms=delay or 0.0
        )
        self._sync_fields = {
            **tl.sync_fields(),
            "video_delay_ms": delay,
            "video_delay_source": delay_source,
        }
        self.warnings.extend(tl.warnings() + delay_warnings(delay, hud))
        if delay is not None and self.capture is not None:
            # 지연을 쟀으니 '미측정' 경고는 필요 없다
            self.capture.warnings = [
                w for w in self.capture.warnings if w != START_DELAY_WARNING
            ]
        session = self._write_session(self._session_dict(status, **extra))
        # 끝난 뒤 관제 화면에 남겨 둘 마지막 숫자 (새로 기록하지 않고 녹화 중 값을 멈춰 둔다)
        self.final_stats = {
            **self.live_stats(),
            "elapsed_ms": end_t,
            "foreground": None,
            "capture_alive": None,
            "status": status,
            "effective_fps": extra.get("effective_fps"),
        }
        return session

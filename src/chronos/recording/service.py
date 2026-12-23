"""녹화 관제 서비스: 웹 화면과 녹화 코어 사이의 한 층.

웹(FastAPI)은 이 클래스의 메서드만 부른다. 화면을 바꿔도(웹·명령줄) 이 층은 그대로다.
- 상태(status), 설정(settings), 시작·종료, 사전 점검, 로그
- 세션 목록·자세히·요약·삭제·폴더 열기
- 1초마다 게임 상태를 보는 감시 스레드 (자동 녹화)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from chronos.recording.core import RecorderConfig, RecordingCore
from chronos.recording.ffmpeg_capture import find_ffmpeg, pick_encoder
from chronos.recording.inputs import LOL_WINDOW_TITLE
from chronos.recording.session_format import RecordingSession
from chronos.recording.supervisor import (
    AutoRecorder,
    Check,
    delete_session,
    list_sessions,
    preflight,
    session_detail,
    session_insights,
)

SESSION_ID_RE = re.compile(r"^rec_[A-Za-z0-9_]+$")
ENCODERS = ("h264_nvenc", "h264_qsv", "libx264")


@dataclass
class Settings:
    """화면에서 바꿀 수 있는 녹화 설정. 녹화 중에는 바꿀 수 없다."""

    auto: bool = True
    inputs: bool = True
    events: bool = True
    encoder: str = "h264_nvenc"
    fps: int = 60
    width: int = 1920
    height: int = 1080
    monitor: int = 0

    def validate(self) -> None:
        if self.encoder not in ENCODERS:
            raise ValueError(f"encoder must be one of {ENCODERS}")
        if self.fps not in (30, 60):
            raise ValueError("fps must be 30 or 60")
        if not (640 <= self.width <= 7680 and 360 <= self.height <= 4320):
            raise ValueError("resolution out of range")
        if not 0 <= self.monitor <= 8:
            raise ValueError("monitor out of range")

    def to_config(self) -> RecorderConfig:
        return RecorderConfig(
            width=self.width,
            height=self.height,
            fps=self.fps,
            encoder=self.encoder,
            output_idx=self.monitor,
            inputs_enabled=self.inputs,
            game_events_enabled=self.events,
        )


class SessionNotFound(LookupError):
    pass


class RecorderService:
    def __init__(
        self,
        store: Path,
        *,
        demo: bool = False,
        window_title: str = LOL_WINDOW_TITLE,
        fetch: Callable[[], dict[str, Any] | None] | None = None,
    ) -> None:
        self.store = store
        self.demo = demo
        self.window_title = window_title
        self.settings = Settings()
        self.started_at = time.time()
        self._logs: deque[dict[str, Any]] = deque(maxlen=400)
        self._log_seq = 0
        self._log_lock = threading.Lock()
        self._preflight: list[Check] = []
        self._preflight_at: float | None = None
        self._preflight_running = False
        self._stop_flag = threading.Event()
        self._watch_thread: threading.Thread | None = None
        self._last_core: RecordingCore | None = (
            None  # 끝난 뒤 화면에 멈춰 보여 줄 마지막 녹화
        )

        self.demo_game = None
        if demo:
            from chronos.recording.demo import DemoGame

            self.demo_game = DemoGame()
        if fetch is None:
            if self.demo_game is not None:
                fetch = self.demo_game.fetch
            else:
                from chronos.recording.live_client import fetch_live_client

                fetch = fetch_live_client
        self._fetch = fetch
        self.rec = AutoRecorder(
            fetch=self._fetch, make_core=self._make_core, on_log=self.log
        )
        self.log(
            "관제 서비스 시작" + (" (데모: 가짜 게임이 곧 시작됩니다)" if demo else "")
        )
        self.recover_orphans()
        if not demo and sys.platform == "win32":
            self._auto_pick_encoder()

    def _auto_pick_encoder(self) -> None:
        """실제 모드 시작 시 이 PC 에서 되는 인코더를 골라 기본값으로 둔다 (화면에서 바꿀 수 있음)."""
        exe = find_ffmpeg()
        if exe is None:
            self.log("FFmpeg 를 찾지 못했습니다. 사전 점검을 확인하세요.", "warn")
            return
        enc = pick_encoder(exe)
        if enc is None:
            self.log("쓸 수 있는 인코더가 없습니다 (nvenc/qsv/x264 모두 실패).", "warn")
            return
        self.settings.encoder = enc
        if enc != "h264_nvenc":
            # 내장 그래픽·CPU 인코딩은 60fps 가 버거워 게임이 끊길 수 있다 (내장 그래픽 PC 실측 약 46fps)
            self.settings.fps = 30
        why = {
            "h264_nvenc": "NVIDIA 그래픽카드 있음 → 인코딩 전용 칩",
            "libx264": "NVIDIA 없음(내장 그래픽) → CPU 인코딩 (게임과 그래픽을 나눠 쓰지 않음)",
            "h264_qsv": "NVIDIA 없음, CPU 인코딩 불가 → Intel 내장 인코더",
        }.get(enc, "")
        self.log(f"인코더 자동 선택: {enc}, {self.settings.fps}fps · {why}")

    def recover_orphans(self) -> list[str]:
        """'녹화 중'으로 남은 세션(전원 꺼짐·강제 종료)을 '불완전'으로 정리한다.

        지금 이 서비스가 녹화하는 세션은 건드리지 않는다. 영상 해시·길이는 채우지 않는다
        (영상 파일이 깨졌을 수 있으므로).
        """
        fixed: list[str] = []
        base = self.store / "recordings"
        if not base.is_dir():
            return fixed
        for f in base.glob("rec_*/session.json"):
            if self._is_current(f.parent.name):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if data.get("status") != "recording":
                continue
            data["status"] = "incomplete"
            data.setdefault("warnings", []).append(
                "비정상 종료로 마무리되지 않음 (관제 시작 시 '불완전'으로 정리)"
            )
            RecordingSession.from_dict(data)  # 형식 확인 후 저장
            tmp = f.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            tmp.replace(f)
            fixed.append(f.parent.name)
        if fixed:
            self.log(
                f"비정상 종료 세션 {len(fixed)}개를 '불완전'으로 정리: {', '.join(fixed)}",
                "warn",
            )
        return fixed

    # ---------------------------------------------------------------- 로그
    def log(self, msg: str, level: str = "info") -> None:
        with self._log_lock:
            self._log_seq += 1
            self._logs.append(
                {"seq": self._log_seq, "ts": time.time(), "level": level, "msg": msg}
            )

    def logs(self, after: int = 0) -> list[dict[str, Any]]:
        with self._log_lock:
            return [e for e in self._logs if e["seq"] > after]

    # ---------------------------------------------------------------- 부품
    def _make_core(self) -> RecordingCore:
        cfg = self.settings.to_config()
        if self.demo:
            from chronos.recording.demo import DemoCapture, DemoInput

            cap: Any = DemoCapture
            src = DemoInput(cfg.width, cfg.height) if cfg.inputs_enabled else None
        else:
            from chronos.recording.ffmpeg_capture import CaptureConfig, FfmpegCapture
            from chronos.recording.inputs import WindowsInputSource

            cap_cfg = CaptureConfig(
                fps=cfg.fps,
                encoder=cfg.encoder,
                output_idx=cfg.output_idx,
                region=cfg.region,
            )

            def cap(out, log, clock):
                return FfmpegCapture(cap_cfg, out, log, clock)

            src = (
                WindowsInputSource(cfg.keys_allowlist, window_title=self.window_title)
                if cfg.inputs_enabled
                else None
            )
        core = RecordingCore(
            artifact_root=self.store,
            config=cfg,
            capture_factory=cap,
            input_source=src,
            live_fetch=self._fetch if cfg.game_events_enabled else None,
        )
        self._last_core = (
            core  # 관제 화면을 닫아 둔 채 녹화해도 끝난 뒤 보여 줄 수 있게
        )
        return core

    # ---------------------------------------------------------------- 감시 스레드
    def start_watch(self, interval_s: float = 1.0) -> None:
        def loop() -> None:
            while not self._stop_flag.wait(interval_s):
                self.tick()

        self._watch_thread = threading.Thread(target=loop, daemon=True)
        self._watch_thread.start()

    def tick(self) -> None:
        try:
            self.rec.tick()
        except Exception as e:  # noqa: BLE001 — 감시는 멈추지 않고 로그만 남긴다
            self.log(f"감시 오류: {type(e).__name__}: {e}", "error")

    def shutdown(self) -> None:
        self._stop_flag.set()
        if self.rec.recording:
            self.rec.stop(aborted=True)

    # ---------------------------------------------------------------- 녹화
    def start_recording(self) -> str:
        if self.rec.recording:
            raise RuntimeError("이미 녹화 중")
        try:
            path = self.rec.start_manual()
        except Exception as e:
            self.log(f"시작 실패: {type(e).__name__}: {e}", "error")
            raise
        assert path is not None
        return path.name

    def stop_recording(self) -> dict[str, Any]:
        if not self.rec.recording:
            raise RuntimeError("녹화 중이 아님")
        session = self.rec.stop()
        return {"session_id": session.session_id, "status": session.status.value}

    def restart_demo_game(self) -> None:
        if self.demo_game is None:
            raise RuntimeError("데모 모드가 아님")
        self.demo_game.restart()
        self.log("데모: 새 가짜 게임을 3초 뒤 시작합니다")

    # ---------------------------------------------------------------- 설정
    def get_settings(self) -> dict[str, Any]:
        return asdict(self.settings)

    def update_settings(self, changes: dict[str, Any]) -> dict[str, Any]:
        allowed = {f.name for f in fields(Settings)}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"unknown settings: {sorted(unknown)}")
        only_auto = set(changes) <= {"auto"}
        if self.rec.recording and not only_auto:
            raise RuntimeError("녹화 중에는 설정을 바꿀 수 없습니다")
        new = Settings(**(asdict(self.settings) | changes))
        new.validate()
        self.settings = new
        self.rec.auto = new.auto
        self.log("설정 변경: " + ", ".join(f"{k}={v}" for k, v in changes.items()))
        return asdict(new)

    # ---------------------------------------------------------------- 사전 점검
    def run_preflight(self, *, wait: bool = False) -> None:
        if self._preflight_running:
            return
        self._preflight_running = True

        def work() -> None:
            try:
                checks = preflight(self.store, self.settings.encoder)
                if self.demo:
                    checks.insert(
                        0,
                        Check(
                            "모드", None, "데모: 가짜 게임·가짜 부품 (실제 녹화 안 함)"
                        ),
                    )
                self._preflight = checks
                self._preflight_at = time.time()
                bad = [c.name for c in checks if c.ok is False]
                self.log("사전 점검 완료" + (f" — 확인 필요: {', '.join(bad)}" if bad else " — 모두 정상"),
                         "warn" if bad else "info")  # fmt: skip
            finally:
                self._preflight_running = False

        th = threading.Thread(target=work, daemon=True)
        th.start()
        if wait:
            th.join()

    def preflight_result(self) -> dict[str, Any]:
        return {
            "running": self._preflight_running,
            "checked_at": self._preflight_at,
            "checks": [asdict(c) for c in self._preflight],
        }

    # ---------------------------------------------------------------- 상태
    def status(self) -> dict[str, Any]:
        core = self.rec.core
        live = core.live_stats() if core else None
        # 녹화가 끝나면 마지막 녹화의 최종 숫자를 따로 준다 (화면이 '—'로 비지 않게)
        last_core = self._last_core if core is None else None
        last = None
        if last_core is not None and last_core.final_stats is not None:
            last = {**last_core.final_stats, "session_id": last_core.session_dir.name}
        try:
            du = shutil.disk_usage(
                self.store if self.store.exists() else self.store.parent
            )
            disk = {"free_bytes": du.free, "total_bytes": du.total}
        except OSError:
            disk = None
        return {
            "mode": "demo" if self.demo else "live",
            "platform": sys.platform,
            "store": str(self.store / "recordings"),
            "disk": disk,
            "recording": core is not None,
            "manual": self.rec.manual if core else None,
            "session_id": core.session_dir.name if core else None,
            "game_state": self.rec.state.value,
            "hold_until_game_ends": self.rec.hold_until_game_ends,
            "auto": self.rec.auto,
            "live": live,
            "last": last,
            "uptime_s": time.time() - self.started_at,
            "log_seq": self._log_seq,
        }

    def live_feed(self) -> dict[str, Any]:
        """마우스 궤적·최근 이벤트. 녹화가 끝나면 마지막 녹화 내용을 멈춘 채로 돌려준다.

        새로 기록하는 것은 없다 (입력은 녹화 중·게임 창이 앞일 때만 기록, 12-22 합의).
        끝난 뒤에는 녹화 중에 이미 모은 화면용 버퍼를 그대로 보여 줄 뿐이다.
        """
        core = self.rec.core
        if core is not None:
            self._last_core = core
            return {
                "recording": True,
                "session_id": core.session_dir.name,
                "now_ms": core.clock(),
                "region": list(core.config.region),
                "inputs": list(core.recent_inputs)[-400:],
                "events": list(core.recent_events)[-30:],
            }
        last = getattr(self, "_last_core", None)
        if last is None:
            return {"recording": False, "inputs": [], "events": [], "now_ms": None}
        inputs = list(last.recent_inputs)[-400:]
        events = list(last.recent_events)[-30:]
        # 시계를 마지막 기록 시각에 멈춘다 (화면의 '최근 2분'·'최근 3초'가 그 시점 기준이 됨)
        frozen = max([r["t_ms"] for r in inputs] + [e["t_ms"] for e in events] + [0])
        return {
            "recording": False,
            "ended": True,
            "session_id": last.session_dir.name,
            "now_ms": frozen,
            "region": list(last.config.region),
            "inputs": inputs,
            "events": events,
        }

    # ---------------------------------------------------------------- 세션
    def _dir(self, sid: str) -> Path:
        if not SESSION_ID_RE.match(sid):
            raise SessionNotFound(sid)
        d = self.store / "recordings" / sid
        if not (d / "session.json").is_file():
            raise SessionNotFound(sid)
        return d

    def _is_current(self, sid: str) -> bool:
        return self.rec.core is not None and self.rec.core.session_dir.name == sid

    def sessions(self) -> list[dict[str, Any]]:
        out = []
        for r in list_sessions(self.store):
            row = asdict(r)
            row["recording"] = self._is_current(r.session_id)
            out.append(row)
        return out

    def detail(self, sid: str) -> dict[str, Any]:
        d = session_detail(self._dir(sid), self.store)
        out = asdict(d)
        out["recording"] = self._is_current(sid)
        return out

    def insights(self, sid: str) -> dict[str, Any]:
        return session_insights(self._dir(sid))

    def delete(self, sid: str) -> None:
        if self._is_current(sid):
            raise RuntimeError("녹화 중인 세션은 지울 수 없습니다")
        delete_session(self._dir(sid), self.store)
        self.log(f"세션 삭제: {sid}", "warn")

    def open_folder(self, sid: str | None = None) -> str:
        folder = self._dir(sid) if sid else self.store / "recordings"
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)  # type: ignore[attr-defined]
            return "opened"
        return str(folder)  # Windows 가 아니면 경로만 돌려준다

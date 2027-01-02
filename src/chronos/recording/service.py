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
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from chronos.recording.core import RecorderConfig, RecordingCore
from chronos.recording.ffmpeg_capture import find_ffmpeg, pick_encoder
from chronos.recording.inputs import LOL_WINDOW_TITLE
from chronos.recording.quiet import Patience, full_screen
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
from chronos.recording.window_capture import WindowInfo, WindowRecorder, list_windows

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


def _replay_screen_open() -> bool:
    """공식 Replay API 가 답하면 지금 화면은 리플레이다 (EnableReplayApi=1 일 때만 알 수 있음)."""
    from chronos.recording.replay_api import ReplayApi

    return ReplayApi().playback() is not None


class RecorderService:
    def __init__(
        self,
        store: Path,
        *,
        demo: bool = False,
        window_title: str = LOL_WINDOW_TITLE,
        fetch: Callable[[], dict[str, Any] | None] | None = None,
        lcu_factory: Callable[[], Any] | None = None,
        replay_factory: Callable[[Any, Callable[[str], None]], Any] | None = None,
        replay_screen: Callable[[], bool] | None = None,
        windows: Callable[[], list[WindowInfo]] | None = None,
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
        # 리플레이 모드 (끝난 경기 리플레이를 고른 챔피언 팀 시야로 녹화)
        self._lcu_factory = lcu_factory
        self._replay_factory = replay_factory
        if replay_screen is None and not demo:
            replay_screen = _replay_screen_open
        self._replay_screen = replay_screen
        self._replay_lock = threading.Lock()
        self._replay_thread: threading.Thread | None = None
        self._replay_job: dict[str, Any] | None = None
        self._replay_screen_warned = False
        self._hl_lock = threading.Lock()  # 하이라이트 만들기 (한 번에 하나)
        self._hl_thread: threading.Thread | None = None
        self._hl_job: dict[str, Any] | None = None
        # 영상 창 녹화 (게임이 아닌 창 하나를 사람이 골라 찍음, 게임 세션과 따로 저장)
        if windows is None:
            windows = list_windows
            if demo:
                from chronos.recording.demo import demo_windows

                windows = demo_windows
        self.window = WindowRecorder(
            store, self._make_window_capture, windows=windows, log=self.log
        )
        self.rec = AutoRecorder(
            fetch=self._fetch,
            make_core=self._make_core,
            on_log=self.log,
            blocked=self._auto_blocked,
        )
        self.log(
            "관제 서비스 시작" + (" (데모: 가짜 게임이 곧 시작됩니다)" if demo else "")
        )
        self.recover_orphans()
        if stale := self.window.recover():
            self.log(
                f"중간에 끊긴 영상 창 녹화 {len(stale)}개를 '불완전'으로 정리", "warn"
            )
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
        cfg, sound = self.settings.to_config(), None
        if self.demo:
            from chronos.recording.demo import DemoCapture, DemoInput

            cap: Any = DemoCapture
            src = DemoInput(cfg.width, cfg.height) if cfg.inputs_enabled else None
        else:
            from chronos.recording.ffmpeg_capture import CaptureConfig, FfmpegCapture
            from chronos.recording.game_audio import GameAudio
            from chronos.recording.inputs import WindowsInputSource, game_region

            cap_cfg = CaptureConfig(
                fps=cfg.fps,
                encoder=cfg.encoder,
                output_idx=cfg.output_idx,
                region=cfg.region,
            )

            def cap(out, log, clock):
                return FfmpegCapture(cap_cfg, out, log, clock)

            sound = GameAudio
            if area := game_region(self.window_title):
                x, y, w, h = area
                cfg = replace(cfg, region_x=x, region_y=y, width=w, height=h)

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
            audio_factory=sound,
        )
        self._last_core = (
            core  # 관제 화면을 닫아 둔 채 녹화해도 끝난 뒤 보여 줄 수 있게
        )
        return core

    def _make_window_capture(
        self, win: WindowInfo, out: Path, log: Path, clock: Callable[[], int]
    ) -> tuple[Any, dict[str, Any]]:
        """영상 창 녹화용 캡처와 info.json 에 남길 영상 설정."""
        s = self.settings
        if self.demo:
            from chronos.recording.demo import DemoCapture

            return DemoCapture(out, log, clock), {"encoder": "demo", "max_fps": s.fps}
        from chronos.recording.ffmpeg_capture import CaptureConfig, FfmpegCapture

        cfg = CaptureConfig(
            fps=s.fps, encoder=s.encoder, hwnd=win.hwnd, draw_mouse=False
        )
        cap = FfmpegCapture(cfg, out, log, clock)
        return cap, {"encoder": s.encoder, "max_fps": s.fps}

    # ---------------------------------------------------------------- 감시 스레드
    def start_watch(self, interval_s: float = 1.0) -> None:
        def loop() -> None:
            while not self._stop_flag.wait(interval_s):
                self.tick()

        self._watch_thread = threading.Thread(target=loop, daemon=True)
        self._watch_thread.start()

    def tick(self) -> None:
        for step in (self.window.tick, self.rec.tick):
            try:
                step()
            except Exception as e:  # noqa: BLE001 — 감시는 멈추지 않고 로그만 남긴다
                self.log(f"감시 오류: {type(e).__name__}: {e}", "error")

    def prepare_exit(self) -> dict[str, Any]:
        """관제 종료 버튼: 녹화 중이면 정상 종료(저장)하고, 리플레이 녹화 중이면 막는다."""
        if self.replay_running():
            raise RuntimeError(
                "리플레이 녹화 중에는 관제를 끌 수 없습니다 (끝난 뒤 다시 누르세요)"
            )
        if self.highlight_running():
            raise RuntimeError("하이라이트를 만드는 중입니다 (끝난 뒤 다시 누르세요)")
        saved = None
        if self.rec.recording:
            session = self.rec.stop()
            saved = session.session_id
            self.log(f"관제 종료 전에 녹화를 끝내고 저장: {saved}")
        if window_saved := self.window.stop("관제 종료"):
            saved = saved or window_saved["id"]
        self.log("관제 종료 요청", "warn")
        return {"stopping": True, "saved_session": saved}

    def shutdown(self) -> None:
        self._stop_flag.set()
        if self.rec.recording:
            self.rec.stop(aborted=True)
        self.window.stop("관제 종료")

    # ---------------------------------------------------------------- 녹화
    def start_recording(self) -> str:
        if self.rec.recording:
            raise RuntimeError("이미 녹화 중")
        self._need_no_window_recording()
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

    # ---------------------------------------------------------------- 영상 창 녹화
    def _need_no_window_recording(self) -> None:
        if self.window.running:
            raise RuntimeError("영상 창 녹화 중입니다. 먼저 영상 창 녹화를 끝내세요")

    def window_list(self) -> list[dict[str, Any]]:
        return [asdict(w) for w in self.window.windows()]

    def start_window(self, hwnd: int, minutes: float | None = None) -> dict[str, Any]:
        if self.rec.recording:
            raise RuntimeError("게임 녹화 중에는 영상 창을 녹화할 수 없습니다")
        if self.replay_running():
            raise RuntimeError("리플레이 녹화 중에는 영상 창을 녹화할 수 없습니다")
        try:
            self.window.start(hwnd, minutes)
        except Exception as e:
            self.log(f"영상 창 녹화 시작 실패: {type(e).__name__}: {e}", "error")
            raise
        return self.window.status()

    def stop_window(self) -> dict[str, Any]:
        last = self.window.stop()
        if last is None:
            raise RuntimeError("영상 창 녹화 중이 아님")
        return last

    def open_window_folder(self) -> str:
        return self._open(self.window.base)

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
            "window": self.window.status(),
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

    # ---------------------------------------------------------------- 리플레이 모드
    def _auto_blocked(self) -> bool:
        """자동 녹화를 막을 때: 리플레이 모드 녹화 중이거나 리플레이 화면이 열려 있음.

        자동 녹화를 막 시작하려는 순간에만 불린다. 영상 창 녹화는 막지 않고 비켜 준다:
        본인 게임 녹화가 먼저이고, 두 개를 같이 찍으면 게임이 끊길 수 있다.
        """
        if self.replay_running():
            return True
        if self._replay_screen is not None and self._replay_screen():
            if not self._replay_screen_warned:  # 매초 쌓이지 않게 한 번만
                self._replay_screen_warned = True
                self.log(
                    "리플레이 화면이라 자동 녹화하지 않습니다 (리플레이 녹화를 쓰세요)",
                    "warn",
                )
            return True
        self._replay_screen_warned = False
        if self.window.stop("게임이 시작돼 게임 녹화로 바꿈"):
            self.log("게임이 시작돼 영상 창 녹화를 저장하고 끝냈습니다", "warn")
        return False

    def _lcu(self) -> Any:
        if self.demo and self._lcu_factory is None:
            raise RuntimeError("데모 모드에서는 리플레이 녹화를 쓸 수 없습니다")
        if self._lcu_factory is not None:
            return self._lcu_factory()
        from chronos.recording.lcu import LcuClient

        try:
            return LcuClient.from_lockfile()
        except (OSError, ValueError) as e:
            raise RuntimeError(f"롤 클라이언트를 찾지 못함 (켜져 있나요?): {e}") from e

    def replay_games(self, n: int = 10) -> list[dict[str, Any]]:
        """최근 경기 목록 (이름 없음)."""
        lcu = self._lcu()
        out = []
        for g in lcu.recent_games(max(1, min(20, n))):
            out.append(
                {
                    "game_id": g.game_id,
                    "created_ms": g.created_ms,
                    "game_mode": g.game_mode,
                    "map_id": g.map_id,
                    "duration_s": g.duration_s,
                    "champion_name": g.champion_name,
                    "win": g.win,
                    "kda": g.kda,
                    "replay_state": lcu.replay_state(g.game_id) or "unknown",
                }
            )
        return out

    def replay_people(self, game_id: int) -> list[dict[str, Any]]:
        """참가자 10명: 챔피언·팀·나 여부만 (소환사 이름 없음)."""
        return [
            {
                "participant_id": x.participant_id,
                "champion_alias": x.champion_alias,
                "champion_name": x.champion_name,
                "team": x.team,
                "is_me": x.is_me,
            }
            for x in self._lcu().participants(game_id)
        ]

    def replay_running(self) -> bool:
        t = self._replay_thread
        return t is not None and t.is_alive()

    def replay_status(self) -> dict[str, Any]:
        with self._replay_lock:
            job = dict(self._replay_job) if self._replay_job else None
        return {"running": self.replay_running(), "job": job}

    def start_replay(
        self,
        game_id: int,
        follow: str = "me",
        start_s: float = 0.0,
        minutes: float | None = None,
    ) -> dict[str, Any]:
        if self.rec.recording:
            raise RuntimeError("화면 녹화 중에는 리플레이 녹화를 시작할 수 없습니다")
        if self.replay_running():
            raise RuntimeError("이미 리플레이 녹화 중")
        self._need_no_window_recording()
        if start_s < 0 or (minutes is not None and not 0 < minutes <= 120):
            raise ValueError("시작 시각은 0 이상, 길이는 0~120분")
        lcu = self._lcu()
        end_s = None if minutes is None else start_s + minutes * 60

        def log(msg: str) -> None:
            self.log(f"리플레이: {msg}")
            with self._replay_lock:
                if self._replay_job is not None:
                    self._replay_job["step"] = msg

        if self._replay_factory is not None:
            recorder = self._replay_factory(lcu, log)
        else:
            from chronos.recording.replay_api import ReplayApi
            from chronos.recording.replay_mode import ReplayRecorder

            recorder = ReplayRecorder(lcu, ReplayApi(), root=self.store, log=log)
        with self._replay_lock:
            self._replay_job = {
                "game_id": game_id, "follow": follow, "start_s": start_s,
                "end_s": end_s, "started_at": time.time(), "step": "준비 중",
                "state": "running", "session_id": None, "status": None,
                "warnings": [], "error": None,
            }  # fmt: skip

        def work() -> None:
            try:
                r = recorder.run(game_id, follow, start_s=start_s, end_s=end_s)
                upd = {
                    "state": "done", "session_id": r.session_dir.name,
                    "status": r.status, "warnings": list(r.warnings),
                }  # fmt: skip
            except Exception as e:  # noqa: BLE001 — 화면에 실패 이유를 보여 준다
                self.log(f"리플레이 녹화 실패: {type(e).__name__}: {e}", "error")
                upd = {"state": "failed", "error": str(e)}
            with self._replay_lock:
                self._replay_job = {**(self._replay_job or {}), **upd}

        self._replay_thread = threading.Thread(target=work, daemon=True)
        self._replay_thread.start()
        self.log(f"리플레이 녹화 시작: 경기 {game_id} · {follow}")
        return self.replay_status()

    def confirm_fog(self, sid: str, confirmed: bool) -> dict[str, Any]:
        """사람이 영상을 보고 '그 팀 시야였다/아니었다' 를 적는다."""
        from chronos.recording.replay_mode import confirm_fog

        mode = confirm_fog(self._dir(sid), confirmed)
        self.log(f"시야 확인 {sid}: {'맞음' if confirmed else '아님'} → {mode}")
        return {"session_id": sid, "capture_mode": mode}

    # ---------------------------------------------------------------- 하이라이트
    def highlight_running(self) -> bool:
        t = self._hl_thread
        return t is not None and t.is_alive()

    def highlight_status(self) -> dict[str, Any]:
        with self._hl_lock:
            job = dict(self._hl_job) if self._hl_job else None
        return {"running": self.highlight_running(), "job": job}

    def _guess_champion(self, d: Path) -> str | None:
        """본인(리플레이는 따라간) 챔피언 추정. 모르면 None → 화면에서 사람이 고른다."""
        data = json.loads((d / "session.json").read_text(encoding="utf-8"))
        rp = data.get("replay")
        if rp:
            try:
                people = self._lcu().participants(rp["game_id"])
            except Exception:  # noqa: BLE001 — 클라이언트가 꺼져 있으면 사람이 고른다
                return None
            pid = rp.get("followed_participant_id")
            return next((x.champion_name for x in people if x.participant_id == pid), None)  # fmt: skip
        team = (data.get("game") or {}).get("player_team")
        if team is None:
            return None
        from chronos.preprocessing.scene_selection import find_champion, read_events

        return find_champion(*read_events(d, team))

    def highlight_options(self, sid: str) -> dict[str, Any]:
        """고를 수 있는 챔피언, 추정한 본인 챔피언, 이미 만든 결과."""
        from chronos.recording.highlights import OUT_DIR, read_moments

        d = self._dir(sid)
        champions = sorted(read_moments(d)[2])
        guess = self._guess_champion(d) if champions else None
        made = self.store / OUT_DIR / sid / "highlights.json"
        done = json.loads(made.read_text(encoding="utf-8")) if made.is_file() else None
        return {
            "champions": champions,
            "guess": guess if guess in champions else None,
            "made": done,
        }

    def start_highlights(self, sid: str, champion: str, top: int = 6) -> dict[str, Any]:
        from chronos.recording import highlights

        d = self._dir(sid)
        if self.rec.recording or self.replay_running() or self.window.running:
            raise RuntimeError("녹화 중에는 하이라이트를 만들 수 없습니다 (끊김 방지)")
        if champion not in highlights.read_moments(d)[2]:
            raise ValueError("킬 기록에 없는 챔피언입니다")
        with self._hl_lock:
            if self.highlight_running():
                raise RuntimeError("이미 하이라이트를 만드는 중")
            self._hl_job = {"session_id": sid, "champion": champion, "state": "running",
                            "step": "장면 고르는 중", "clips": 0, "error": None}  # fmt: skip

            def update(**kw: Any) -> None:
                with self._hl_lock:
                    self._hl_job = {**(self._hl_job or {}), **kw}

            def work() -> None:
                try:
                    out, items = highlights.build(
                        d, champion, top=top, frames=self._timeline_frames(d),
                        root=self.store, on_step=lambda m: update(step=m),
                        wait=Patience(self._playing, say=lambda m: update(step=m)),
                        look=None if self.demo else highlights.default_look(),
                    )  # fmt: skip
                    update(state="done" if out else "empty", clips=len(items))
                    self.log(f"하이라이트 {sid}: 장면 {len(items)}개")
                except Exception as e:  # noqa: BLE001 — 화면에 실패 이유를 보여 준다
                    self.log(f"하이라이트 실패: {type(e).__name__}: {e}", "error")
                    update(state="failed", error=str(e))

            self._hl_thread = threading.Thread(target=work, daemon=True)
            self._hl_thread.start()
        return self.highlight_status()

    def _playing(self) -> bool:
        """녹화 중이거나 다른 게임을 전체 화면으로 하고 있으면 영상 만들기를 멈춘다."""
        return bool(self.rec.recording) or (not self.demo and full_screen())

    def _timeline_frames(self, d: Path) -> list[dict[str, Any]] | None:
        """리플레이 녹화에는 용·바론 이벤트가 없어 롤 클라이언트에서 채운다 (꺼져 있으면 생략)."""
        data = json.loads((d / "session.json").read_text(encoding="utf-8"))
        if not data.get("replay"):
            return None
        try:
            return self._lcu().timeline(data["replay"]["game_id"])[1]
        except Exception:  # noqa: BLE001
            self.log("하이라이트: 롤 클라이언트가 없어 용·바론 표시는 뺍니다", "warn")
            return None

    def open_highlights(self, sid: str, *, play: bool) -> str:
        from chronos.recording.highlights import OUT_DIR

        self._dir(sid)
        folder = self.store / OUT_DIR / sid
        video = folder / "highlights.mp4"
        if not video.is_file():
            raise RuntimeError("아직 만든 하이라이트가 없습니다")
        if play and sys.platform == "win32":
            os.startfile(video)  # type: ignore[attr-defined]
            return "opened"
        return str(video) if play else self._open(folder)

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
        return self._open(self._dir(sid) if sid else self.store / "recordings")

    @staticmethod
    def _open(folder: Path) -> str:
        folder.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(folder)  # type: ignore[attr-defined]
            return "opened"
        return str(folder)  # Windows 가 아니면 경로만 돌려준다

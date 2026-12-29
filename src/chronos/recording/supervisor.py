"""자동 녹화 판단과 세션 목록. 화면(GUI) 없이 테스트할 수 있게 GUI 와 분리했다.

자동 녹화 규칙 (쉽게):
- Live Client 가 "본인이 직접 하는 게임"으로 2번 연속 응답하면 → 녹화 시작
- 5번 연속 응답이 없으면(게임 끝, 클라이언트 닫힘) → 녹화 종료
- **리플레이·관전은 녹화하지 않는다.** 응답에 본인 플레이어(activePlayer)가 없거나
  플레이어 목록과 맞지 않으면 관전으로 본다 (관전 화면은 안개가 없어 판단 근거로 못 씀).
  이 판별은 Riot 문서 기준 추정이며 실제 리플레이로 확인 전이다.
"""

from __future__ import annotations

import contextlib
import json
import platform
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Protocol

from chronos.recording.ffmpeg_capture import find_ffmpeg
from chronos.recording.live_client import active_player_side
from chronos.recording.session_format import SESSION_FILE, check_session_dir


class GameState(str, Enum):
    NO_GAME = "no_game"  # 응답 없음
    PLAYING = "playing"  # 본인이 하는 게임
    SPECTATING = "spectating"  # 리플레이·관전 (녹화 안 함)


def classify(data: dict[str, Any] | None) -> GameState:
    if not data or "gameData" not in data:
        return GameState.NO_GAME
    team, _ = active_player_side(data)
    return GameState.PLAYING if team else GameState.SPECTATING


class CoreLike(Protocol):
    session_dir: Path

    def start(self) -> Path: ...
    def stop(self, *, aborted: bool = False) -> Any: ...


@dataclass
class AutoRecorder:
    """1초마다 tick() 을 부르면 게임 상태에 따라 녹화를 켜고 끈다.

    수동 시작·종료(start_manual/stop)도 같은 객체로 한다.
    여러 스레드(GUI, 감시 스레드)에서 불러도 되게 잠금을 쓴다.
    """

    fetch: Callable[[], dict[str, Any] | None]
    make_core: Callable[[], CoreLike]
    start_after: int = 2
    stop_after: int = 5
    retry_after: int = 30  # 자동 시작이 실패하면 이만큼(초) 쉬고 다시 해 본다
    # True 를 돌려주면 자동 시작하지 않는다 (리플레이 모드 녹화 중·리플레이 화면).
    # 2026-12-24: 리플레이 하나가 본인 게임으로 잘못 자동 녹화된 일이 있었다.
    blocked: Callable[[], bool] | None = None
    auto: bool = True
    on_log: Callable[[str], None] = lambda msg: None
    state: GameState = GameState.NO_GAME
    core: CoreLike | None = None
    manual: bool = False  # 수동으로 켠 녹화는 자동 종료하지 않음
    _playing_streak: int = 0
    _gone_streak: int = 0
    _retry_wait: int = 0
    # 게임 중에 사람이 멈추면, 그 게임이 끝날 때까지 자동으로 다시 켜지 않는다
    hold_until_game_ends: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def recording(self) -> bool:
        return self.core is not None

    def _start(self, manual: bool) -> Path:
        core = self.make_core()
        self.core = core
        self.manual = manual
        try:
            path = core.start()
        except Exception:
            # 시작 못 했는데 '녹화 중'으로 남으면 다음 게임 자동 녹화가 막힌다 (2026-12-29 실제 발생)
            self.core = None
            with contextlib.suppress(Exception):  # 원래 실패 이유를 가리지 않게
                core.stop(aborted=True)
            raise
        self.on_log(f"녹화 시작 ({'수동' if manual else '자동'}): {path.name}")
        return path

    def start_manual(self) -> Path | None:
        with self._lock:
            if self.core is not None:
                return None
            return self._start(manual=True)

    def stop(self, *, aborted: bool = False) -> Any:
        with self._lock:
            if self.core is None:
                return None
            core, self.core = self.core, None
            if self.state is GameState.PLAYING:
                self.hold_until_game_ends = True
            session = core.stop(aborted=aborted)
            status = getattr(getattr(session, "status", None), "value", session)
            self.on_log(f"녹화 종료: {core.session_dir.name} ({status})")
            return session

    def tick(self) -> GameState:
        new = classify(self.fetch())
        if new != self.state:
            self.on_log(f"게임 상태: {self.state.value} → {new.value}")
        self.state = new
        self._playing_streak = (
            self._playing_streak + 1 if new is GameState.PLAYING else 0
        )
        self._gone_streak = self._gone_streak + 1 if new is GameState.NO_GAME else 0
        if new is GameState.NO_GAME:
            self.hold_until_game_ends = False
            self._retry_wait = 0
        elif self._retry_wait > 0:
            self._retry_wait -= 1

        if not self.auto:
            return new
        if (
            self.core is None
            and not self.hold_until_game_ends
            and self._retry_wait == 0
            and self._playing_streak >= self.start_after
            and not (self.blocked is not None and self.blocked())
        ):
            with self._lock:
                if self.core is None:
                    try:
                        self._start(manual=False)
                    except Exception:
                        self._retry_wait = self.retry_after
                        raise
        elif (
            self.core is not None
            and not self.manual
            and self._gone_streak >= self.stop_after
        ):
            self.stop()
        return new


# ---------------------------------------------------------------- 세션 목록


@dataclass(frozen=True)
class SessionRow:
    session_id: str
    status: str
    started_at_utc: str
    duration_s: float | None
    player_team: str | None
    problems: int  # 형식 검사 문제 수 (-1 = session.json 읽기 실패)
    capture_mode: str | None = (
        None  # pov_recording / team_fog_replay / observer_replay / unknown
    )


def list_sessions(artifact_root: Path, *, check: bool = True) -> list[SessionRow]:
    """recordings/ 아래 세션을 최신순으로. check=True 면 형식 검사 문제 수도 센다."""
    rows: list[SessionRow] = []
    base = artifact_root / "recordings"
    if not base.is_dir():
        return rows
    for d in base.iterdir():
        f = d / SESSION_FILE
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            rows.append(SessionRow(d.name, "unreadable", "", None, None, -1, None))
            continue
        ms = (data.get("video") or {}).get("duration_ms")
        rows.append(
            SessionRow(
                session_id=d.name,
                status=data.get("status", "?"),
                started_at_utc=data.get("started_at_utc", ""),
                duration_s=None if ms is None else ms / 1000,
                player_team=(data.get("game") or {}).get("player_team"),
                problems=len(check_session_dir(d, artifact_root)) if check else 0,
                capture_mode=data.get("capture_mode"),
            )
        )
    rows.sort(key=lambda r: r.started_at_utc, reverse=True)
    return rows


# ---------------------------------------------------------------- 세션 자세히 보기


@dataclass(frozen=True)
class SessionDetail:
    session_id: str
    status: str
    started_at_utc: str
    ended_at_utc: str | None
    duration_s: float | None
    match_id: str | None
    player_team: str | None
    encoder: str | None
    resolution: str
    counts: dict[str, int]  # 파일별 줄 수 (inputs, game_events, clock)
    gaps: list[dict[str, Any]]
    warnings: list[str]
    problems: list[str]
    size_bytes: int
    # 실제 프레임 통계 (FFmpeg 로그에서, 없으면 None = 미측정)
    effective_fps: float | None = None
    frames: int | None = None
    duplicated_frames: int | None = None
    dropped_frames: int | None = None
    # 시간 맞추기 결과 (session.json sync 칸)
    sync_status: str | None = None
    sync_residual_ms: float | None = None
    video_delay_ms: float | None = None
    capture_mode: str | None = None
    replay: dict[str, Any] | None = None  # 리플레이 모드 정보 (따라간 챔피언·시야 확인)


def _count_lines(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open("rb") as f:
        return sum(1 for line in f if line.strip())


def session_detail(session_dir: Path, artifact_root: Path) -> SessionDetail:
    data = json.loads((session_dir / SESSION_FILE).read_text(encoding="utf-8"))
    video = data.get("video") or {}
    ms = video.get("duration_ms")
    return SessionDetail(
        session_id=session_dir.name,
        status=data.get("status", "?"),
        started_at_utc=data.get("started_at_utc", ""),
        ended_at_utc=data.get("ended_at_utc"),
        duration_s=None if ms is None else ms / 1000,
        match_id=(data.get("game") or {}).get("match_id"),
        player_team=(data.get("game") or {}).get("player_team"),
        encoder=video.get("encoder"),
        resolution=f"{video.get('width', '?')}x{video.get('height', '?')} @ {video.get('fps', '?')}",
        counts={
            "inputs": _count_lines(session_dir / "inputs.jsonl"),
            "game_events": _count_lines(session_dir / "game_events.jsonl"),
            "clock": _count_lines(session_dir / "clock.jsonl"),
        },
        gaps=list(data.get("gaps") or []),
        warnings=list(data.get("warnings") or []),
        problems=check_session_dir(session_dir, artifact_root),
        size_bytes=sum(f.stat().st_size for f in session_dir.iterdir() if f.is_file()),
        effective_fps=video.get("effective_fps"),
        frames=video.get("frames"),
        duplicated_frames=video.get("duplicated_frames"),
        dropped_frames=video.get("dropped_frames"),
        sync_status=(data.get("sync") or {}).get("status"),
        sync_residual_ms=(data.get("sync") or {}).get("fit_residual_ms_p95"),
        video_delay_ms=(data.get("sync") or {}).get("video_delay_ms"),
        capture_mode=data.get("capture_mode"),
        replay=data.get("replay"),
    )


def delete_session(session_dir: Path, artifact_root: Path) -> None:
    """세션 폴더 삭제. recordings/ 바로 아래 rec_ 폴더만 지울 수 있다 (실수 방지)."""
    base = (artifact_root / "recordings").resolve()
    target = session_dir.resolve()
    if target.parent != base or not target.name.startswith("rec_"):
        raise ValueError(f"not a recording session folder: {session_dir}")
    shutil.rmtree(target)


# ---------------------------------------------------------------- 사전 점검


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool | None  # None = 모름/해당 없음
    detail: str


def _ffmpeg_has(exe: str, args: list[str], needle: str) -> bool | None:
    try:
        out = subprocess.run(
            [exe, "-hide_banner", *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = out.stdout + out.stderr
    return needle in text and "Unknown" not in text


def preflight(store: Path, encoder: str, *, min_free_gb: float = 20.0) -> list[Check]:
    """녹화 전에 확인할 것들. 몇 초 걸릴 수 있어 GUI 는 별도 스레드에서 부른다."""
    checks: list[Check] = []
    checks.append(
        Check("운영체제", sys.platform == "win32", platform.platform(terse=True))
    )
    exe = find_ffmpeg()
    checks.append(
        Check("FFmpeg", exe is not None, exe or "없음 (PATH 또는 CHRONOS_FFMPEG)")
    )
    if exe:
        dda = _ffmpeg_has(exe, ["-h", "filter=ddagrab"], "ddagrab")
        checks.append(
            Check(
                "화면 캡처 ddagrab",
                dda,
                "있음" if dda else "없음 (Windows 용 6.0+ 필요)",
            )
        )
        enc = _ffmpeg_has(exe, ["-h", f"encoder={encoder}"], encoder)
        checks.append(Check(f"인코더 {encoder}", enc, "있음" if enc else "없음"))
    try:
        probe = store if store.exists() else store.parent
        free_gb = shutil.disk_usage(probe).free / 1e9
        checks.append(
            Check(
                "저장 공간", free_gb >= min_free_gb, f"{free_gb:.0f} GB 남음 · {store}"
            )
        )
    except OSError as e:
        checks.append(Check("저장 공간", None, str(e)))
    return checks


# ---------------------------------------------------------------- 세션 내용 요약 (관제 화면용)


def _iter_rows(path: Path):
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    return  # 마지막 줄이 잘린 경우 (비정상 종료)


def session_insights(session_dir: Path, *, bin_ms: int = 60_000) -> dict[str, Any]:
    """세션 기록을 분 단위로 요약: 입력 활동량, 공식 이벤트 목록, 빈 구간.

    시각은 모두 녹화 시계 t_ms 기준이다 (영상 시각 = t_ms - video_start_t_ms).
    """
    data = json.loads((session_dir / SESSION_FILE).read_text(encoding="utf-8"))
    bins: dict[int, dict[str, int]] = {}
    last_t = 0
    for r in _iter_rows(session_dir / "inputs.jsonl"):
        t = int(r.get("t_ms", 0))
        last_t = max(last_t, t)
        b = bins.setdefault(t // bin_ms, {"moves": 0, "clicks": 0, "keys": 0})
        kind = r.get("type", "")
        if kind == "mouse_move":
            b["moves"] += 1
        elif kind == "mouse_down":
            b["clicks"] += 1
        elif kind == "key_down":
            b["keys"] += 1
    events: list[dict[str, Any]] = []
    first_game: tuple[int, int] | None = None
    for r in _iter_rows(session_dir / "game_events.jsonl"):
        last_t = max(last_t, int(r.get("t_ms", 0)))
        if r.get("kind") == "game_time" and first_game is None:
            first_game = (int(r["t_ms"]), int(r["game_time_ms"]))
        if r.get("kind") == "event":
            events.append(
                {
                    "t_ms": r["t_ms"],
                    "event_time_ms": r.get("event_time_ms"),
                    "name": r.get("event_name"),
                    "payload": r.get("payload", {}),
                }
            )
    video = data.get("video") or {}
    start = int(video.get("video_start_t_ms") or 0)
    dur = video.get("duration_ms")
    total_ms = max(last_t, start + int(dur or 0))
    n_bins = total_ms // bin_ms + 1
    return {
        "bin_ms": bin_ms,
        "total_ms": total_ms,
        "video_start_t_ms": start,
        "game_start_t_ms": None
        if first_game is None
        else first_game[0] - first_game[1],
        "activity": [
            bins.get(i, {"moves": 0, "clicks": 0, "keys": 0}) for i in range(n_bins)
        ],
        "events": events,
        "gaps": data.get("gaps") or [],
    }

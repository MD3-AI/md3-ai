"""녹화 세션 저장 형식 v0.1 (docs/recording/RECORDING_SESSION_FORMAT.md).

녹화 파트 내부 형식이다. `schemas/` 공통 계약으로 옮길지는 B 확인 후 정한다.
여기서는 공통 계약을 가져다 쓰기만 하고 바꾸지 않는다.

쉽게 말해:
- `RecordingSession` = session.json 한 개의 모양
- `check_session_dir()` = 세션 폴더가 규칙대로인지 보고 문제 목록을 돌려준다
- `to_video_artifact()`, `to_sync_map()` = 처리 단계(B)가 쓰는 공통 계약으로 바꾼다
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal, Self

from pydantic import Field, StrictBool, StrictFloat, StrictStr, model_validator

from chronos.schemas.contracts import (
    CaptureMode,
    Contract,
    NonBlank,
    NonNegative,
    SyncAnchor,
    SyncMap,
    SyncStatus,
    VideoArtifact,
)

FORMAT_VERSION = "rec-0.3"  # 0.3: 리플레이 모드(capture_mode·replay·replay_api) · 0.2: self_state, A·S 키
# 이전 판(0.1·0.2)도 그대로 읽힌다.

# 경기 내부 참가자 번호(1~10), 세션 ID 모양(rec_시작시각_무작위)
ParticipantId = Annotated[int, Field(strict=True, ge=1, le=10)]
SessionId = Annotated[str, Field(strict=True, pattern=r"^rec_[A-Za-z0-9_]+$")]

# 세션 폴더 안 파일 이름 (고정)
SESSION_FILE = "session.json"
VIDEO_FILE = "video.mp4"
INPUTS_FILE = "inputs.jsonl"
GAME_EVENTS_FILE = "game_events.jsonl"
CLOCK_FILE = "clock.jsonl"

# 기본 허용 키. 이 밖의 키는 녹화 프로그램이 읽지도 않는다 (채팅 글자 차단).
DEFAULT_KEYS_ALLOWLIST = (
    "Q", "W", "E", "R", "D", "F",
    "A", "S",  # A: 공격 이동, S: 정지 (rec-0.2)
    "1", "2", "3", "4", "5", "6", "7",
    "B", "TAB",
)  # fmt: skip

# Live Client 응답에서 이름이 들어 있는 칸. 저장 파일에 있으면 안 된다.
FORBIDDEN_NAME_KEYS = frozenset(
    {
        "riotId",
        "riotIdGameName",
        "riotIdTagLine",
        "summonerName",
        "puuid",
        "KillerName",
        "VictimName",
        "Assisters",
        "Recipient",
        "Acer",
    }
)


def _check_relative(path: str) -> str:
    """artifact_root 밖으로 나가는 경로를 막는다 (VideoArtifact 규칙과 같음)."""
    p = PurePosixPath(path.replace("\\", "/"))
    if not p.parts or p.is_absolute() or ".." in p.parts or ":" in p.parts[0]:
        raise ValueError("relative_path must stay inside artifact root")
    return path


# ---------------------------------------------------------------- session.json


class RecordingStatus(str, Enum):
    RECORDING = "recording"  # 녹화 중 (또는 꺼지기 전 마지막 상태)
    COMPLETED = "completed"  # 정상 종료
    ABORTED = "aborted"  # 사용자가 중지
    INCOMPLETE = "incomplete"  # 비정상 종료, 파일 일부만 있음


class GameInfo(Contract):
    """경기 정보. 녹화 중에는 대부분 비어 있고 종료 후 채운다."""

    platform_id: StrictStr | None = None
    game_id: NonNegative | None = None
    match_id: StrictStr | None = None
    patch: StrictStr | None = None
    queue_id: NonNegative | None = None
    map_id: NonNegative | None = None
    player_team: Literal["blue", "red"] | None = None
    # 경기 내부 번호(1~10)만. Riot ID·PUUID 는 저장하지 않는다.
    player_participant_id: ParticipantId | None = None
    resolved_by: StrictStr | None = None  # 예: post_game_lcu, riot_api
    resolved_at_utc: StrictStr | None = None


class VideoInfo(Contract):
    relative_path: NonBlank
    sha256: StrictStr | None = None  # 종료 후 계산. 녹화 중에는 없음
    capture_method: NonBlank  # 예: ffmpeg_ddagrab
    encoder: StrictStr | None = None
    width: NonNegative
    height: NonNegative
    fps: StrictFloat = Field(gt=0)
    # 녹화한 화면 영역 [x, y, 너비, 높이] (모니터 픽셀)
    capture_region_px: tuple[NonNegative, NonNegative, NonNegative, NonNegative]
    video_start_t_ms: NonNegative  # 첫 프레임을 쓴 시점의 t_ms
    duration_ms: NonNegative | None = None
    dropped_frames: NonNegative | None = None  # 인코더가 버린 프레임 (FFmpeg drop)
    # 종료 후 FFmpeg 통계에서 채운다 (rec-0.1 에 추가한 선택 칸, 없으면 미측정)
    frames: NonNegative | None = None  # 파일에 들어간 프레임 수
    # FFmpeg 가 복사해 채운 프레임 수 (보통 0)
    duplicated_frames: NonNegative | None = None
    # 실제로 새로 찍힌 화면 수 / 초 = (frames - duplicated_frames) / 길이.
    # 영상은 캡처된 간격 그대로(가변 fps) 저장하므로 설정 fps 보다 낮으면 그만큼 못 찍은 것이다.
    # 단, 로딩 화면처럼 화면이 안 바뀌는 구간도 프레임이 적게 나온다.
    effective_fps: StrictFloat | None = Field(default=None, ge=0)
    # 영상에 넣은 소리. 게임 프로세스 소리만 담으며, 없으면 소리 없는 영상 (rec-0.1 선택 칸)
    audio: Literal["game"] | None = None

    @model_validator(mode="after")
    def check_path(self) -> Self:
        _check_relative(self.relative_path)
        return self


class InputsInfo(Contract):
    enabled: StrictBool
    relative_path: StrictStr | None = None
    method: Literal["polling", "hook", "raw_input"] = "polling"
    poll_hz: StrictFloat | None = Field(default=None, gt=0)
    foreground_only: Literal[True] = True  # 합의 원칙: 게임 창이 앞일 때만
    keys_allowlist: list[NonBlank] = Field(
        default_factory=lambda: list(DEFAULT_KEYS_ALLOWLIST)
    )
    coordinate_space: Literal["screen_px"] = "screen_px"
    coordinate_origin: Literal["capture_region"] = "capture_region"

    @model_validator(mode="after")
    def check_path(self) -> Self:
        if self.enabled and not self.relative_path:
            raise ValueError("enabled inputs need relative_path")
        if self.relative_path:
            _check_relative(self.relative_path)
        return self


class GameEventsInfo(Contract):
    enabled: StrictBool
    relative_path: StrictStr | None = None
    # replay_api: 리플레이 모드 (게임 시각 = Replay API 재생 시각, 이벤트 = 리플레이의 공식 이벤트)
    source: Literal["live_client_data", "replay_api"] = "live_client_data"
    poll_hz: StrictFloat | None = Field(default=None, gt=0)
    dropped_fields: list[NonBlank] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_path(self) -> Self:
        if self.enabled and not self.relative_path:
            raise ValueError("enabled game_events need relative_path")
        if self.relative_path:
            _check_relative(self.relative_path)
        return self


class SyncInfo(Contract):
    relative_path: NonBlank
    status: SyncStatus = SyncStatus.UNAVAILABLE
    game_time_offset_ms: StrictFloat | None = None
    fit_residual_ms_p95: StrictFloat | None = Field(default=None, ge=0)
    # 영상 0초가 video_start_t_ms 보다 늦게 시작한 정도 (rec-0.2). 없으면 0 으로 본다.
    video_delay_ms: StrictFloat | None = None
    video_delay_source: Literal["hud_clock", "manual"] | None = None

    @model_validator(mode="after")
    def check_path(self) -> Self:
        _check_relative(self.relative_path)
        return self


class FogCheckInfo(Contract):
    """녹화 영상 미니맵으로 본 시야 자동 확인 결과 (recording/fog_check.py)."""

    result: Literal["blue", "red", "both", "unknown"]
    frames: NonNegative
    agree: StrictFloat = Field(ge=0, le=1)
    blue_level: StrictFloat | None = None  # 블루 본진 구석 밝기 중앙값
    red_level: StrictFloat | None = None
    method: Literal["minimap_base_corners"] = "minimap_base_corners"


class ReplayInfo(Contract):
    """리플레이 모드 녹화 정보 (rec-0.3). 이름은 저장하지 않는다."""

    game_id: NonNegative
    followed_participant_id: ParticipantId | None = None
    followed_champion: StrictStr | None = None  # 영문 이름 (예: LeeSin)
    followed_is_me: StrictBool | None = None
    followed_team: Literal["blue", "red"] | None = None
    fog_requested: Literal["blue", "red", "both"] | None = None  # 키로 요청한 시야
    fog_method: Literal["replay_key", "manual"] | None = None
    # 실제로 그 팀 시야였는지: True(확인) / False(아님) / None(미확인 → capture_mode unknown)
    fog_verified: StrictBool | None = None
    fog_verified_by: StrictStr | None = None  # 예: user, minimap_check
    fog_check: FogCheckInfo | None = (
        None  # 자동 확인 결과 (사람 확인이 있으면 사람이 우선)
    )
    camera_attached: StrictBool | None = None
    recorded_by: Literal["replay_api_recording"] = "replay_api_recording"
    record_start_game_s: StrictFloat | None = Field(default=None, ge=0)
    record_end_game_s: StrictFloat | None = Field(default=None, ge=0)


class DataPolicy(Contract):
    contains_third_party_info: StrictBool = True
    training_allowed: StrictBool = False  # C6/C7 합의 전 기본 false
    share_allowed: StrictBool = False
    note: StrictStr | None = None


class Gap(Contract):
    """기록이 빈 구간. 예: 게임 창이 뒤로 감, API 응답 없음."""

    kind: Literal["focus_lost", "live_client_unavailable", "capture_interrupted"]
    start_t_ms: NonNegative
    end_t_ms: NonNegative

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.end_t_ms < self.start_t_ms:
            raise ValueError("gap end before start")
        return self


class RecordingSession(Contract):
    schema_version: Literal["rec-0.1", "rec-0.2", "rec-0.3"] = FORMAT_VERSION
    session_id: SessionId
    status: RecordingStatus
    recorder_version: NonBlank
    config_hash: NonBlank
    started_at_utc: NonBlank
    ended_at_utc: StrictStr | None = None
    # pov_recording: 직접 플레이 녹화 · team_fog_replay: 한 팀 시야 리플레이(시야 확인됨)
    # observer_replay: 둘 다 보이는 리플레이(학습·판단 근거 금지) · unknown: 시야 미확인 리플레이
    capture_mode: Literal[
        CaptureMode.POV_RECORDING,
        CaptureMode.TEAM_FOG_REPLAY,
        CaptureMode.OBSERVER_REPLAY,
        CaptureMode.UNKNOWN,
    ] = CaptureMode.POV_RECORDING
    replay: ReplayInfo | None = None
    game: GameInfo = Field(default_factory=GameInfo)
    video: VideoInfo
    inputs: InputsInfo
    game_events: GameEventsInfo
    sync: SyncInfo
    environment: dict[str, Any] = Field(default_factory=dict)
    data_policy: DataPolicy = Field(default_factory=DataPolicy)
    gaps: list[Gap] = Field(default_factory=list)
    warnings: list[StrictStr] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_completed(self) -> Self:
        done = self.status is RecordingStatus.COMPLETED
        if done and (not self.ended_at_utc or self.video.duration_ms is None):
            raise ValueError("completed session needs ended_at_utc and duration")
        is_replay = self.capture_mode is not CaptureMode.POV_RECORDING
        if is_replay and self.replay is None:
            raise ValueError("replay capture_mode needs replay info")
        if self.capture_mode is CaptureMode.TEAM_FOG_REPLAY and not (
            self.replay
            and self.replay.fog_verified
            and self.replay.fog_requested in ("blue", "red")
        ):
            raise ValueError("team_fog_replay needs a verified blue/red fog")
        if (
            self.capture_mode is CaptureMode.OBSERVER_REPLAY
            and self.data_policy.training_allowed
        ):
            raise ValueError("observer_replay must not be training data")
        return self


# ---------------------------------------------------------------- JSONL 한 줄


class InputEvent(Contract):
    """inputs.jsonl 한 줄. type 마다 필요한 칸이 다르다."""

    t_ms: NonNegative
    type: Literal["mouse_move", "mouse_down", "mouse_up", "key_down", "key_up", "focus"]
    x: NonNegative | None = None
    y: NonNegative | None = None
    button: Literal["left", "right", "middle"] | None = None
    key: StrictStr | None = None
    foreground: StrictBool | None = None

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        mouse = self.type.startswith("mouse")
        if mouse and (self.x is None or self.y is None):
            raise ValueError(f"{self.type} needs x, y")
        if self.type in ("mouse_down", "mouse_up") and self.button is None:
            raise ValueError(f"{self.type} needs button")
        if self.type.startswith("key") and not self.key:
            raise ValueError(f"{self.type} needs key")
        if self.type == "focus" and self.foreground is None:
            raise ValueError("focus needs foreground")
        return self


class GameEventLine(Contract):
    """game_events.jsonl 한 줄. payload 안은 Live Client 형식을 줄인 것."""

    t_ms: NonNegative
    # camera (rec-0.3, 리플레이 모드): 카메라가 고른 챔피언을 따라가는지 바뀐 때.
    # payload.follow=false 구간은 자동 연출 화면(따라가던 챔피언 사망 등)이다.
    kind: Literal["game_time", "event", "player_state", "self_state", "camera"]
    game_time_ms: NonNegative | None = None
    event_id: NonNegative | None = None
    event_name: StrictStr | None = None
    event_time_ms: NonNegative | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    players: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if self.kind == "game_time" and self.game_time_ms is None:
            raise ValueError("game_time needs game_time_ms")
        if self.kind == "event" and (self.event_id is None or not self.event_name):
            raise ValueError("event needs event_id and event_name")
        return self


class ClockLine(Contract):
    """clock.jsonl 한 줄 = 시계 기준점 하나."""

    t_ms: NonNegative
    video_time_ms: NonNegative
    game_time_ms: NonNegative
    source: NonBlank = "live_client"


# ---------------------------------------------------------------- 읽기·검사


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def load_session(session_dir: Path) -> RecordingSession:
    data = json.loads((session_dir / SESSION_FILE).read_text(encoding="utf-8"))
    return RecordingSession.from_dict(data)


def iter_jsonl(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    """(줄 번호, 내용). 빈 줄은 건너뛴다. 마지막 줄이 잘린 경우는 호출 쪽이 처리."""
    with path.open(encoding="utf-8") as f:
        for no, line in enumerate(f, 1):
            if line.strip():
                yield no, json.loads(line)


def _find_name_keys(obj: Any, prefix: str = "") -> list[str]:
    """중첩된 dict/list 안에서 이름 칸을 찾는다."""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FORBIDDEN_NAME_KEYS:
                found.append(prefix + k)
            found += _find_name_keys(v, f"{prefix}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found += _find_name_keys(v, f"{prefix}{i}.")
    return found


def _check_lines(
    path: Path, model: type[Contract], label: str, problems: list[str]
) -> list[Any]:
    """JSONL 파일을 줄마다 검사: 형식, t_ms 오름차순, 이름 칸 없음."""
    rows: list[Any] = []
    last_t = -1
    try:
        lines = list(iter_jsonl(path))
    except json.JSONDecodeError as e:
        problems.append(f"{label}: JSON 깨짐 (줄 {e.lineno})")
        return rows
    for no, raw in lines:
        names = _find_name_keys(raw)
        if names:
            problems.append(f"{label}:{no}: 이름 칸 있음 {names}")
        try:
            row = model.from_dict(raw)
        except ValueError as e:
            problems.append(f"{label}:{no}: 형식 오류 {e.errors()[0]['msg']}")  # type: ignore[attr-defined]
            continue
        if row.t_ms < last_t:
            problems.append(f"{label}:{no}: t_ms 가 줄어듦 ({last_t} → {row.t_ms})")
        last_t = row.t_ms
        rows.append(row)
    return rows


def check_session_dir(session_dir: Path, artifact_root: Path) -> list[str]:
    """세션 폴더가 형식 v0.1 규칙을 지키는지 검사. 문제 없으면 빈 목록.

    문서 8절 검사 규칙을 코드로 옮긴 것이다.
    """
    problems: list[str] = []
    try:
        session = load_session(session_dir)
    except FileNotFoundError:
        return [f"{SESSION_FILE} 없음"]
    except (json.JSONDecodeError, ValueError) as e:
        return [f"{SESSION_FILE} 형식 오류: {e}"]

    if session_dir.name != session.session_id:
        problems.append("폴더 이름과 session_id 가 다름")

    def resolve(rel: str) -> Path:
        return artifact_root / rel

    # 영상: 파일 존재, 해시 일치
    video_path = resolve(session.video.relative_path)
    if not video_path.is_file():
        problems.append(f"영상 파일 없음: {session.video.relative_path}")
    elif session.video.sha256 and sha256_file(video_path) != session.video.sha256:
        problems.append("영상 sha256 불일치")
    if session.status is RecordingStatus.COMPLETED and not session.video.sha256:
        problems.append("completed 인데 영상 sha256 없음")

    # 입력: 허용 키, 녹화 영역 안 좌표
    if session.inputs.enabled and session.inputs.relative_path:
        p = resolve(session.inputs.relative_path)
        if not p.is_file():
            problems.append(f"입력 파일 없음: {session.inputs.relative_path}")
        else:
            allow = set(session.inputs.keys_allowlist)
            _, _, w, h = session.video.capture_region_px
            for ev in _check_lines(p, InputEvent, INPUTS_FILE, problems):
                if ev.key is not None and ev.key not in allow:
                    problems.append(f"{INPUTS_FILE}: 허용 목록 밖 키 t_ms={ev.t_ms}")
                if ev.x is not None and (ev.x >= w or (ev.y or 0) >= h):
                    problems.append(f"{INPUTS_FILE}: 녹화 영역 밖 좌표 t_ms={ev.t_ms}")

    # 공식 이벤트
    if session.game_events.enabled and session.game_events.relative_path:
        p = resolve(session.game_events.relative_path)
        if not p.is_file():
            problems.append(f"이벤트 파일 없음: {session.game_events.relative_path}")
        else:
            _check_lines(p, GameEventLine, GAME_EVENTS_FILE, problems)

    # 시계 기준점: 영상 시각 = t_ms - video_start_t_ms 인지
    p = resolve(session.sync.relative_path)
    if not p.is_file():
        problems.append(f"시계 파일 없음: {session.sync.relative_path}")
    else:
        for c in _check_lines(p, ClockLine, CLOCK_FILE, problems):
            if c.video_time_ms != c.t_ms - session.video.video_start_t_ms:
                problems.append(
                    f"{CLOCK_FILE}: video_time_ms 계산 불일치 t_ms={c.t_ms}"
                )

    if session.data_policy.training_allowed:
        problems.append("경고: training_allowed=true (C6/C7 합의 전)")
    return problems


# ---------------------------------------------------------------- 공통 계약으로


def read_anchors(session: RecordingSession, artifact_root: Path) -> list[SyncAnchor]:
    """clock.jsonl 의 video_time_ms 는 'FFmpeg 시작 기준' 이라 잰 시작 지연만큼 뺀다."""
    path = artifact_root / session.sync.relative_path
    delay = round(session.sync.video_delay_ms or 0.0)
    return [
        SyncAnchor(
            game_time_ms=c.game_time_ms,
            video_time_ms=max(0, c.video_time_ms - delay),
            source=c.source,
        )
        for c in (ClockLine.from_dict(raw) for _, raw in iter_jsonl(path))
    ]


def to_video_artifact(session: RecordingSession, artifact_id: str) -> VideoArtifact:
    """경기 ID 와 해시가 채워진 세션만 바꿀 수 있다 (VideoArtifact 필수 칸)."""
    if not session.game.match_id or not session.video.sha256:
        raise ValueError("match_id and video sha256 must be resolved first")
    return VideoArtifact(
        artifact_id=artifact_id,
        match_id=session.game.match_id,
        relative_path=session.video.relative_path,
        sha256=session.video.sha256,
        capture_mode=CaptureMode.POV_RECORDING,
        width=session.video.width,
        height=session.video.height,
        fps=session.video.fps,
        duration_ms=session.video.duration_ms,
        provenance={
            "session_id": session.session_id,
            "recorder_version": session.recorder_version,
            "format_version": session.schema_version,
            "training_allowed": session.data_policy.training_allowed,
        },
    )


def to_sync_map(
    session: RecordingSession, artifact_id: str, artifact_root: Path
) -> SyncMap:
    return SyncMap(
        sync_id=f"sync_{session.session_id}",
        artifact_id=artifact_id,
        anchors=read_anchors(session, artifact_root),
        drift_ms=session.sync.fit_residual_ms_p95,
        status=session.sync.status,
        config_hash=session.config_hash,
    )

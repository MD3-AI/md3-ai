"""Shared data contracts for Chronos Coach (Week 1 draft).

NOTE (ADR-001): Implemented with Python standard-library dataclasses and strict
runtime validation so offline unit tests run before pydantic>=2 is installed in
the shared Python 3.12.10 environment. Field names and validation semantics match
docs/CHRONOS_COACH_DESIGN.md Section 5 and include the proposed `capture_mode`
extension for Fog-of-War visibility verification (pending Role B review).

──[합의 필요 #3] pydantic으로 바꿀지, 언제 바꿀지 ─────────────────────────
무엇을 정하나: 이 파일의 데이터 모양(계약)을 dataclass로 둘지 pydantic v2로 바꿀지
지금 상태:     동경 PC에 pydantic이 없어서 임시로 dataclass로 만듦
왜 같이 정하나: 종수님의 FastAPI·DB 코드가 이 파일 위에 올라간다.
               종수님 코드가 쌓인 뒤에 바꾸면 양쪽 다 고쳐야 해서 비싸다.
선택지:        A) 지금 바로 pydantic v2로 전환 (동경 제안)
               B) 종수님 API 시작할 때 전환
정하면 바꿀 곳: 이 파일 전체, pyproject.toml에 pydantic 추가
               (테스트는 그대로 통과해야 한다)
─────────────────────────────────────────────────────────────────────
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import PurePosixPath
from typing import Any

SCHEMA_VERSION = "1.0"


class ContractValidationError(ValueError):
    """Raised when a contract instance violates schema or domain invariants."""


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractValidationError(f"{name} must be a non-empty string")
    return value


def _require_non_neg_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ContractValidationError(f"{name} must be a non-negative integer")
    return value


def _require_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractValidationError(f"{name} must be an integer")
    return value


def _require_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ContractValidationError(f"{name} must be a number")
    return float(value)


def _coerce_enum(value: Any, enum_cls: type[Enum], name: str) -> Any:
    if isinstance(value, enum_cls):
        return value
    if isinstance(value, str):
        try:
            return enum_cls(value)
        except ValueError as exc:
            allowed = [member.value for member in enum_cls]
            raise ContractValidationError(
                f"{name} must be one of {allowed}, got {value!r}"
            ) from exc
    raise ContractValidationError(f"{name} must be {enum_cls.__name__}, got {type(value).__name__}")


class CoordinateSpace(str, Enum):
    WORLD = "world"
    MINIMAP_NORMALIZED = "minimap_normalized"
    SCREEN_PX = "screen_px"


class Visibility(str, Enum):
    PLAYER_VISIBLE = "player_visible"
    TEAM_VISIBLE = "team_visible"
    OBSERVER_ONLY = "observer_only"
    UNKNOWN = "unknown"


class ConfidenceLevel(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class EvidenceType(str, Enum):
    API_EVENT = "api_event"
    API_FRAME = "api_frame"
    VISION_OBSERVATION = "vision_observation"
    SYNC_ANCHOR = "sync_anchor"
    DERIVED_FEATURE = "derived_feature"
    MODEL_PREDICTION = "model_prediction"
    RULE_OUTPUT = "rule_output"


class SceneType(str, Enum):
    DEATH = "death"
    FIGHT = "fight"
    OBJECTIVE = "objective"


# ──[합의 필요 #2-1] CaptureMode(녹화 방식) 필드를 공통 계약에 넣을지 ─────────
# 무엇을 정하나: 영상마다 "어떻게 녹화했는지"를 기록하는 이 필드를 받아들일지
# 왜 필요한가:   같은 미니맵 아이콘이라도
#                  - 플레이어 화면 녹화 / 팀 시야 리플레이 → 팀이 실제로 본 것
#                  - 관전 리플레이 → 안개 없이 다 보임 (플레이어는 못 봤을 수도)
#                이걸 모르면 "플레이어가 볼 수 있었던 정보만 쓴다"는 원칙을 지킬 수 없다.
# 종수님 쪽 영향: 영상 업로드 API와 DB(artifacts 테이블)에 capture_mode 칸이 생긴다.
#                업로드할 때 사용자가 녹화 방식을 고르게 해야 한다.
# 정하면 바꿀 곳: 이 enum, VideoArtifact, VisionResult, ADR-001 상태(Proposed → Accepted)
# ─────────────────────────────────────────────────────────────────────
class CaptureMode(str, Enum):
    """Proposed shared contract addition (ADR-001) to track Fog-of-War provenance."""

    SYNTHETIC = "synthetic"
    POV_RECORDING = "pov_recording"
    TEAM_FOG_REPLAY = "team_fog_replay"
    OBSERVER_REPLAY = "observer_replay"
    UNKNOWN = "unknown"


class VideoStatus(str, Enum):
    AVAILABLE = "available"
    MISSING = "missing"
    UNSUPPORTED = "unsupported"


class SyncStatus(str, Enum):
    ALIGNED = "aligned"
    UNALIGNED = "unaligned"
    WARNING = "warning"
    UNAVAILABLE = "unavailable"


class VerificationStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    FALLBACK_TEMPLATE = "fallback_template"


def _serialize(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialize(v) for v in obj]
    return obj


@dataclass(frozen=True)
class Location:
    space: CoordinateSpace
    x: float | None
    y: float | None
    zone: str | None = None
    calibration_id: str | None = None

    def __post_init__(self) -> None:
        space = _coerce_enum(self.space, CoordinateSpace, "space")
        object.__setattr__(self, "space", space)
        if (self.x is None) != (self.y is None):
            raise ContractValidationError("x and y must both be provided or both be None")
        if self.x is not None and self.y is not None:
            x = _require_number(self.x, "x")
            y = _require_number(self.y, "y")
            if space == CoordinateSpace.MINIMAP_NORMALIZED:
                if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                    raise ContractValidationError(
                        "minimap_normalized coordinates must be within [0.0, 1.0]"
                    )
            object.__setattr__(self, "x", x)
            object.__setattr__(self, "y", y)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Location:
        return cls(
            space=data["space"],
            x=data.get("x"),
            y=data.get("y"),
            zone=data.get("zone"),
            calibration_id=data.get("calibration_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class ParticipantRecord:
    participant_id: int
    team_id: int
    champion_id: int | None = None
    role: str | None = None

    def __post_init__(self) -> None:
        _require_non_neg_int(self.participant_id, "participant_id")
        _require_int(self.team_id, "team_id")
        if self.champion_id is not None:
            _require_non_neg_int(self.champion_id, "champion_id")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ParticipantRecord:
        return cls(
            participant_id=data["participant_id"],
            team_id=data["team_id"],
            champion_id=data.get("champion_id"),
            role=data.get("role"),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class MatchRecord:
    match_id: str
    patch: str
    queue_id: int | None
    game_duration_ms: int
    source: str
    participants: list[ParticipantRecord]
    status: str = "imported"
    raw_artifact_id: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.match_id, "match_id")
        _require_non_empty_str(self.patch, "patch")
        _require_non_neg_int(self.game_duration_ms, "game_duration_ms")
        _require_non_empty_str(self.source, "source")
        _require_non_empty_str(self.schema_version, "schema_version")
        if self.queue_id is not None:
            _require_non_neg_int(self.queue_id, "queue_id")
        seen_ids: set[int] = set()
        for participant in self.participants:
            if participant.participant_id in seen_ids:
                raise ContractValidationError(
                    f"duplicate participant_id: {participant.participant_id}"
                )
            seen_ids.add(participant.participant_id)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MatchRecord:
        return cls(
            match_id=data["match_id"],
            patch=data["patch"],
            queue_id=data.get("queue_id"),
            game_duration_ms=data["game_duration_ms"],
            source=data["source"],
            participants=[ParticipantRecord.from_dict(p) for p in data["participants"]],
            status=data.get("status", "imported"),
            raw_artifact_id=data.get("raw_artifact_id"),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    match_id: str
    game_time_ms: int
    event_type: str
    participant_ids: list[int]
    payload: dict[str, Any] = field(default_factory=dict)
    location: Location | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.event_id, "event_id")
        _require_non_empty_str(self.match_id, "match_id")
        _require_non_neg_int(self.game_time_ms, "game_time_ms")
        _require_non_empty_str(self.event_type, "event_type")
        for pid in self.participant_ids:
            _require_non_neg_int(pid, "participant_id")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EventRecord:
        loc_data = data.get("location")
        return cls(
            event_id=data["event_id"],
            match_id=data["match_id"],
            game_time_ms=data["game_time_ms"],
            event_type=data["event_type"],
            participant_ids=list(data.get("participant_ids", [])),
            payload=dict(data.get("payload", {})),
            location=Location.from_dict(loc_data) if loc_data is not None else None,
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class VideoArtifact:
    artifact_id: str
    match_id: str
    relative_path: str
    sha256: str
    capture_mode: CaptureMode = CaptureMode.UNKNOWN
    width: int | None = None
    height: int | None = None
    ui_scale: float | None = None
    fps: float | None = None
    duration_ms: int | None = None
    provenance: dict[str, Any] = field(default_factory=dict)
    access_status: str = "unverified"

    def __post_init__(self) -> None:
        _require_non_empty_str(self.artifact_id, "artifact_id")
        _require_non_empty_str(self.match_id, "match_id")
        rel = _require_non_empty_str(self.relative_path, "relative_path")
        normalized_rel = rel.replace("\\", "/")
        path_obj = PurePosixPath(normalized_rel)
        if path_obj.is_absolute() or ".." in path_obj.parts or ":" in path_obj.parts[0]:
            raise ContractValidationError(
                "relative_path must stay inside artifact root (no absolute paths or '..')"
            )
        _require_non_empty_str(self.sha256, "sha256")
        object.__setattr__(
            self,
            "capture_mode",
            _coerce_enum(self.capture_mode, CaptureMode, "capture_mode"),
        )
        if self.width is not None:
            _require_non_neg_int(self.width, "width")
        if self.height is not None:
            _require_non_neg_int(self.height, "height")
        if self.duration_ms is not None:
            _require_non_neg_int(self.duration_ms, "duration_ms")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VideoArtifact:
        return cls(
            artifact_id=data["artifact_id"],
            match_id=data["match_id"],
            relative_path=data["relative_path"],
            sha256=data["sha256"],
            capture_mode=data.get("capture_mode", CaptureMode.UNKNOWN),
            width=data.get("width"),
            height=data.get("height"),
            ui_scale=data.get("ui_scale"),
            fps=data.get("fps"),
            duration_ms=data.get("duration_ms"),
            provenance=dict(data.get("provenance", {})),
            access_status=data.get("access_status", "unverified"),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class SyncAnchor:
    game_time_ms: int
    video_time_ms: int
    source: str = "manual"

    def __post_init__(self) -> None:
        _require_non_neg_int(self.game_time_ms, "game_time_ms")
        _require_non_neg_int(self.video_time_ms, "video_time_ms")
        _require_non_empty_str(self.source, "source")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncAnchor:
        return cls(
            game_time_ms=data["game_time_ms"],
            video_time_ms=data["video_time_ms"],
            source=data.get("source", "manual"),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class SyncMap:
    sync_id: str
    artifact_id: str
    anchors: list[SyncAnchor]
    drift_ms: float | None
    status: SyncStatus
    config_hash: str

    def __post_init__(self) -> None:
        _require_non_empty_str(self.sync_id, "sync_id")
        _require_non_empty_str(self.artifact_id, "artifact_id")
        _require_non_empty_str(self.config_hash, "config_hash")
        object.__setattr__(self, "status", _coerce_enum(self.status, SyncStatus, "status"))
        if self.drift_ms is not None:
            _require_number(self.drift_ms, "drift_ms")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SyncMap:
        return cls(
            sync_id=data["sync_id"],
            artifact_id=data["artifact_id"],
            anchors=[SyncAnchor.from_dict(a) for a in data.get("anchors", [])],
            drift_ms=data.get("drift_ms"),
            status=data["status"],
            config_hash=data["config_hash"],
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class Scene:
    match_id: str
    scene_id: str
    scene_type: SceneType
    start_ms: int
    decision_ms: int
    end_ms: int
    location: Location | None
    subject_participant_ids: list[int]
    video_status: VideoStatus = VideoStatus.MISSING
    sync_status: SyncStatus = SyncStatus.UNAVAILABLE
    evidence_ids: list[str] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.match_id, "match_id")
        _require_non_empty_str(self.scene_id, "scene_id")
        object.__setattr__(
            self, "scene_type", _coerce_enum(self.scene_type, SceneType, "scene_type")
        )
        start = _require_non_neg_int(self.start_ms, "start_ms")
        decision = _require_non_neg_int(self.decision_ms, "decision_ms")
        end = _require_non_neg_int(self.end_ms, "end_ms")
        if not (start <= decision <= end):
            raise ContractValidationError(
                f"scene timestamps must satisfy start_ms <= decision_ms <= end_ms "
                f"(got {start}, {decision}, {end})"
            )
        for pid in self.subject_participant_ids:
            _require_non_neg_int(pid, "subject_participant_id")
        object.__setattr__(
            self, "video_status", _coerce_enum(self.video_status, VideoStatus, "video_status")
        )
        object.__setattr__(
            self, "sync_status", _coerce_enum(self.sync_status, SyncStatus, "sync_status")
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Scene:
        loc_data = data.get("location")
        return cls(
            match_id=data["match_id"],
            scene_id=data["scene_id"],
            scene_type=data["scene_type"],
            start_ms=data["start_ms"],
            decision_ms=data["decision_ms"],
            end_ms=data["end_ms"],
            location=Location.from_dict(loc_data) if loc_data is not None else None,
            subject_participant_ids=list(data.get("subject_participant_ids", [])),
            video_status=data.get("video_status", VideoStatus.MISSING),
            sync_status=data.get("sync_status", SyncStatus.UNAVAILABLE),
            evidence_ids=list(data.get("evidence_ids", [])),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    match_id: str
    scene_id: str
    type: EvidenceType
    source: dict[str, Any]
    observed_at_ms: int
    available_at_ms: int
    visibility: Visibility
    quality: ConfidenceLevel
    payload: dict[str, Any]
    parent_evidence_ids: list[str] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.evidence_id, "evidence_id")
        _require_non_empty_str(self.match_id, "match_id")
        _require_non_empty_str(self.scene_id, "scene_id")
        object.__setattr__(self, "type", _coerce_enum(self.type, EvidenceType, "type"))
        obs = _require_non_neg_int(self.observed_at_ms, "observed_at_ms")
        avail = _require_non_neg_int(self.available_at_ms, "available_at_ms")
        if avail < obs:
            raise ContractValidationError(
                f"available_at_ms ({avail}) cannot precede observed_at_ms ({obs})"
            )
        object.__setattr__(
            self, "visibility", _coerce_enum(self.visibility, Visibility, "visibility")
        )
        object.__setattr__(
            self, "quality", _coerce_enum(self.quality, ConfidenceLevel, "quality")
        )
        if not isinstance(self.source, dict) or not isinstance(self.payload, dict):
            raise ContractValidationError("source and payload must be dictionaries")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Evidence:
        return cls(
            evidence_id=data["evidence_id"],
            match_id=data["match_id"],
            scene_id=data["scene_id"],
            type=data["type"],
            source=dict(data["source"]),
            observed_at_ms=data["observed_at_ms"],
            available_at_ms=data["available_at_ms"],
            visibility=data["visibility"],
            quality=data["quality"],
            payload=dict(data["payload"]),
            parent_evidence_ids=list(data.get("parent_evidence_ids", [])),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class VisionDetection:
    label: str
    confidence: float
    bbox_px: tuple[float, float, float, float]
    center_px: tuple[float, float]
    center_norm: tuple[float, float] | None = None
    track_id: int | None = None
    participant_id: int | None = None
    visibility: Visibility = Visibility.UNKNOWN

    def __post_init__(self) -> None:
        _require_non_empty_str(self.label, "label")
        conf = _require_number(self.confidence, "confidence")
        if not (0.0 <= conf <= 1.0):
            raise ContractValidationError("confidence must be within [0.0, 1.0]")
        object.__setattr__(self, "confidence", conf)
        if len(self.bbox_px) != 4:
            raise ContractValidationError("bbox_px must contain 4 floats (x1, y1, x2, y2)")
        if len(self.center_px) != 2:
            raise ContractValidationError("center_px must contain 2 floats (x, y)")
        if self.center_norm is not None:
            if len(self.center_norm) != 2:
                raise ContractValidationError("center_norm must contain 2 floats (x, y)")
            nx, ny = self.center_norm
            if not (0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0):
                raise ContractValidationError("center_norm values must be within [0.0, 1.0]")
        object.__setattr__(
            self, "visibility", _coerce_enum(self.visibility, Visibility, "visibility")
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class VisionResult:
    scene_id: str
    artifact_id: str | None
    capture_mode: CaptureMode
    calibration_id: str | None
    calibration_matched: bool
    frame_count: int
    detections_by_time_ms: dict[int, list[VisionDetection]]
    evidence: list[Evidence]
    warnings: list[str] = field(default_factory=list)
    is_mock: bool = False
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.scene_id, "scene_id")
        object.__setattr__(
            self,
            "capture_mode",
            _coerce_enum(self.capture_mode, CaptureMode, "capture_mode"),
        )
        _require_non_neg_int(self.frame_count, "frame_count")

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class FeatureSet:
    scene_id: str
    cutoff_ms: int
    features: dict[str, int | float | bool | str | None]
    availability: dict[str, bool]
    evidence_ids: list[str]
    missing_reasons: dict[str, str] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.scene_id, "scene_id")
        _require_non_neg_int(self.cutoff_ms, "cutoff_ms")
        for key, value in self.features.items():
            if value is None and key not in self.missing_reasons:
                raise ContractValidationError(
                    f"missing feature {key!r} (None) must declare a reason in missing_reasons"
                )
        for key, flag in self.availability.items():
            if not isinstance(flag, bool):
                raise ContractValidationError(f"availability[{key!r}] must be a bool")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FeatureSet:
        return cls(
            scene_id=data["scene_id"],
            cutoff_ms=data["cutoff_ms"],
            features=dict(data["features"]),
            availability=dict(data["availability"]),
            evidence_ids=list(data.get("evidence_ids", [])),
            missing_reasons=dict(data.get("missing_reasons", {})),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


# ──[합의 필요 #2-3] 대안에 "실행 난이도"와 "출처" 칸을 추가할지 (ADR-002 3장) ──
# 무엇을 정하나: 아래 두 칸을 추가할지
#   execution_difficulty: low | medium | high | unknown
#       → "안정적인 선택(쉬움)" / "상위권 선택(어려움)"처럼 실력별로 보여주기 위해
#   source: rule_baseline | meta_rule | high_tier_case
#       → 이 대안이 규칙에서 나왔는지, 메타 규칙인지, 상위권 사례인지 표시
# 종수님 쪽 영향: LLM이 만드는 리포트 JSON과 화면(대안 카드)에 칸이 늘어난다.
# 지금 상태:     아직 추가 안 함. 합의 후 추가한다.
# 정하면 바꿀 곳: 이 클래스, analysis/rule_baseline.py(대안 만들 때 값 채우기)
# ─────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class AlternativeAction:
    action: str
    why: str
    expected_effect: str
    conditions: list[str]
    tradeoffs: list[str]
    confidence: ConfidenceLevel
    evidence_ids: list[str]
    probability: float | None = None

    def __post_init__(self) -> None:
        _require_non_empty_str(self.action, "action")
        _require_non_empty_str(self.why, "why")
        _require_non_empty_str(self.expected_effect, "expected_effect")
        object.__setattr__(
            self, "confidence", _coerce_enum(self.confidence, ConfidenceLevel, "confidence")
        )
        if self.probability is not None:
            prob = _require_number(self.probability, "probability")
            if not (0.0 <= prob <= 1.0):
                raise ContractValidationError("probability must be None or within [0.0, 1.0]")
            object.__setattr__(self, "probability", prob)
        if not self.evidence_ids:
            raise ContractValidationError(
                "each alternative action must reference at least one evidence_id"
            )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AlternativeAction:
        return cls(
            action=data["action"],
            why=data["why"],
            expected_effect=data["expected_effect"],
            conditions=list(data.get("conditions", [])),
            tradeoffs=list(data.get("tradeoffs", [])),
            confidence=data["confidence"],
            evidence_ids=list(data["evidence_ids"]),
            probability=data.get("probability"),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class AnalysisEvidence:
    scene_id: str
    decision_ms: int
    observed_action_label: str
    observed_action_evidence_ids: list[str]
    observed_outcome_label: str | None
    observed_outcome_evidence_ids: list[str]
    alternatives: list[AlternativeAction]
    judgment_held: bool
    hold_reason: str | None
    limitations: list[str]
    feature_evidence_ids: list[str]
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.scene_id, "scene_id")
        _require_non_neg_int(self.decision_ms, "decision_ms")
        _require_non_empty_str(self.observed_action_label, "observed_action_label")
        if self.judgment_held and not self.hold_reason:
            raise ContractValidationError("judgment_held=True requires a non-empty hold_reason")

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class SceneReport:
    match_id: str
    scene_id: str
    decision_ms: int
    whose_action: list[int]
    where: str | None
    observed_action: dict[str, Any]
    observed_outcome: dict[str, Any]
    alternatives: list[AlternativeAction]
    limitations: list[str]
    verification_status: VerificationStatus
    pipeline_version: str
    judgment_held: bool = False
    hold_reason: str | None = None
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.match_id, "match_id")
        _require_non_empty_str(self.scene_id, "scene_id")
        _require_non_neg_int(self.decision_ms, "decision_ms")
        _require_non_empty_str(self.pipeline_version, "pipeline_version")
        object.__setattr__(
            self,
            "verification_status",
            _coerce_enum(self.verification_status, VerificationStatus, "verification_status"),
        )
        if self.judgment_held and not self.hold_reason:
            raise ContractValidationError("judgment_held=True requires a non-empty hold_reason")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SceneReport:
        return cls(
            match_id=data["match_id"],
            scene_id=data["scene_id"],
            decision_ms=data["decision_ms"],
            whose_action=list(data.get("whose_action", [])),
            where=data.get("where"),
            observed_action=dict(data["observed_action"]),
            observed_outcome=dict(data["observed_outcome"]),
            alternatives=[AlternativeAction.from_dict(a) for a in data.get("alternatives", [])],
            limitations=list(data.get("limitations", [])),
            verification_status=data["verification_status"],
            pipeline_version=data["pipeline_version"],
            judgment_held=bool(data.get("judgment_held", False)),
            hold_reason=data.get("hold_reason"),
            schema_version=data.get("schema_version", SCHEMA_VERSION),
        )

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))


@dataclass(frozen=True)
class MatchReport:
    report_id: str
    match_id: str
    pipeline_version: str
    cache_key: str
    scenes: list[SceneReport]
    warnings: list[str] = field(default_factory=list)
    is_synthetic_validation: bool = False
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.report_id, "report_id")
        _require_non_empty_str(self.match_id, "match_id")
        _require_non_empty_str(self.pipeline_version, "pipeline_version")
        _require_non_empty_str(self.cache_key, "cache_key")

    def to_dict(self) -> dict[str, Any]:
        return _serialize(asdict(self))

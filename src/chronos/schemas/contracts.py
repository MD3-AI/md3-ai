"""Pydantic v2 models for the shared Chronos Coach JSON contracts."""

from __future__ import annotations

from enum import Enum
from pathlib import PurePosixPath
from typing import Annotated, Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
    model_validator,
)

SCHEMA_VERSION = "1.0"
ContractValidationError = ValidationError
NonBlank = Annotated[StrictStr, Field(pattern=r"\S")]
NonNegative = Annotated[StrictInt, Field(ge=0)]
UnitValue = Annotated[StrictFloat, Field(ge=0, le=1)]


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        return cls.model_validate(data)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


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


class Location(Contract):
    space: CoordinateSpace
    x: StrictFloat | None = None
    y: StrictFloat | None = None
    zone: StrictStr | None = None
    calibration_id: StrictStr | None = None

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must both be provided or both be None")
        if (
            self.space == CoordinateSpace.MINIMAP_NORMALIZED
            and self.x is not None
            and not (0 <= self.x <= 1 and 0 <= self.y <= 1)
        ):
            raise ValueError("minimap_normalized coordinates must be within [0, 1]")
        return self


class ParticipantRecord(Contract):
    participant_id: NonNegative
    team_id: StrictInt
    champion_id: NonNegative | None = None
    role: StrictStr | None = None


class MatchRecord(Contract):
    match_id: NonBlank
    patch: NonBlank
    queue_id: NonNegative | None = None
    game_duration_ms: NonNegative
    source: NonBlank
    participants: list[ParticipantRecord]
    status: StrictStr = "imported"
    raw_artifact_id: StrictStr | None = None
    schema_version: NonBlank = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        ids = [p.participant_id for p in self.participants]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate participant_id")
        return self


class EventRecord(Contract):
    event_id: NonBlank
    match_id: NonBlank
    game_time_ms: NonNegative
    event_type: NonBlank
    participant_ids: list[NonNegative] = Field(default_factory=list)
    payload: dict[str, Any] = Field(default_factory=dict)
    location: Location | None = None
    schema_version: StrictStr = SCHEMA_VERSION


class VideoArtifact(Contract):
    artifact_id: NonBlank
    match_id: NonBlank
    relative_path: NonBlank
    sha256: NonBlank
    capture_mode: CaptureMode = CaptureMode.UNKNOWN
    width: NonNegative | None = None
    height: NonNegative | None = None
    ui_scale: StrictFloat | None = None
    fps: StrictFloat | None = None
    duration_ms: NonNegative | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)
    access_status: StrictStr = "unverified"

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        path = PurePosixPath(self.relative_path.replace("\\", "/"))
        if (
            not path.parts
            or path.is_absolute()
            or ".." in path.parts
            or ":" in path.parts[0]
        ):
            raise ValueError("relative_path must stay inside artifact root")
        return self


class SyncAnchor(Contract):
    game_time_ms: NonNegative
    video_time_ms: NonNegative
    source: NonBlank = "manual"


class SyncMap(Contract):
    sync_id: NonBlank
    artifact_id: NonBlank
    anchors: list[SyncAnchor] = Field(default_factory=list)
    drift_ms: StrictFloat | None = None
    status: SyncStatus
    config_hash: NonBlank


class Scene(Contract):
    match_id: NonBlank
    scene_id: NonBlank
    scene_type: SceneType
    start_ms: NonNegative
    decision_ms: NonNegative
    end_ms: NonNegative
    location: Location | None = None
    subject_participant_ids: list[NonNegative] = Field(default_factory=list)
    video_status: VideoStatus = VideoStatus.MISSING
    sync_status: SyncStatus = SyncStatus.UNAVAILABLE
    evidence_ids: list[StrictStr] = Field(default_factory=list)
    schema_version: StrictStr = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        if not self.start_ms <= self.decision_ms <= self.end_ms:
            raise ValueError(
                "scene timestamps must satisfy start_ms <= decision_ms <= end_ms"
            )
        return self


class Evidence(Contract):
    evidence_id: NonBlank
    match_id: NonBlank
    scene_id: NonBlank
    type: EvidenceType
    source: dict[str, Any]
    observed_at_ms: NonNegative
    available_at_ms: NonNegative
    visibility: Visibility
    quality: ConfidenceLevel
    payload: dict[str, Any]
    parent_evidence_ids: list[StrictStr] = Field(default_factory=list)
    schema_version: StrictStr = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        if self.available_at_ms < self.observed_at_ms:
            raise ValueError("available_at_ms cannot precede observed_at_ms")
        return self


class VisionDetection(Contract):
    label: NonBlank
    confidence: UnitValue
    bbox_px: tuple[StrictFloat, StrictFloat, StrictFloat, StrictFloat]
    center_px: tuple[StrictFloat, StrictFloat]
    center_norm: tuple[UnitValue, UnitValue] | None = None
    track_id: StrictInt | None = None
    participant_id: StrictInt | None = None
    visibility: Visibility = Visibility.UNKNOWN


class VisionResult(Contract):
    scene_id: NonBlank
    artifact_id: StrictStr | None
    capture_mode: CaptureMode
    calibration_id: StrictStr | None
    calibration_matched: StrictBool
    frame_count: NonNegative
    detections_by_time_ms: dict[int, list[VisionDetection]]
    evidence: list[Evidence]
    warnings: list[StrictStr] = Field(default_factory=list)
    is_mock: StrictBool = False
    schema_version: StrictStr = SCHEMA_VERSION


class FeatureSet(Contract):
    scene_id: NonBlank
    cutoff_ms: NonNegative
    features: dict[StrictStr, StrictInt | StrictFloat | StrictBool | StrictStr | None]
    availability: dict[StrictStr, StrictBool]
    evidence_ids: list[StrictStr] = Field(default_factory=list)
    missing_reasons: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    schema_version: StrictStr = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        for key, value in self.features.items():
            if value is None and key not in self.missing_reasons:
                raise ValueError(
                    f"missing feature {key!r} must declare a reason in missing_reasons"
                )
        return self


# ──[합의 필요 #2-3] 대안에 "실행 난이도"와 "출처" 칸을 추가할지 (FUTURE_PLAN.md 3장) ──
# 무엇을 정하나: 아래 두 칸을 추가할지
#   execution_difficulty: low | medium | high | unknown
#       → "안정적인 선택(쉬움)" / "상위권 선택(어려움)"처럼 실력별로 보여주기 위해
#   source: rule_baseline | meta_rule | high_tier_case
#       → 이 대안이 규칙에서 나왔는지, 메타 규칙인지, 상위권 사례인지 표시
# 종수님 쪽 영향: LLM이 만드는 리포트 JSON과 화면(대안 카드)에 칸이 늘어난다.
# 지금 상태:     아직 추가 안 함. 합의 후 추가한다.
# 정하면 바꿀 곳: 이 클래스, analysis/rule_baseline.py(대안 만들 때 값 채우기)
# ─────────────────────────────────────────────────────────────────────


class AlternativeAction(Contract):
    action: NonBlank
    why: NonBlank
    expected_effect: NonBlank
    conditions: list[StrictStr] = Field(default_factory=list)
    tradeoffs: list[StrictStr] = Field(default_factory=list)
    confidence: ConfidenceLevel
    evidence_ids: list[StrictStr] = Field(min_length=1)
    probability: UnitValue | None = None


class AnalysisEvidence(Contract):
    scene_id: NonBlank
    decision_ms: NonNegative
    observed_action_label: NonBlank
    observed_action_evidence_ids: list[StrictStr]
    observed_outcome_label: StrictStr | None
    observed_outcome_evidence_ids: list[StrictStr]
    alternatives: list[AlternativeAction]
    judgment_held: StrictBool
    hold_reason: StrictStr | None
    limitations: list[StrictStr]
    feature_evidence_ids: list[StrictStr]
    schema_version: StrictStr = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        if self.judgment_held and not self.hold_reason:
            raise ValueError("judgment_held=True requires a non-empty hold_reason")
        return self


class SceneReport(Contract):
    match_id: NonBlank
    scene_id: NonBlank
    decision_ms: NonNegative
    whose_action: list[StrictInt] = Field(default_factory=list)
    where: StrictStr | None = None
    observed_action: dict[str, Any]
    observed_outcome: dict[str, Any]
    alternatives: list[AlternativeAction] = Field(default_factory=list)
    limitations: list[StrictStr] = Field(default_factory=list)
    verification_status: VerificationStatus
    pipeline_version: NonBlank
    judgment_held: StrictBool = False
    hold_reason: StrictStr | None = None
    schema_version: StrictStr = SCHEMA_VERSION

    @model_validator(mode="after")
    def check_invariants(self) -> Self:
        if self.judgment_held and not self.hold_reason:
            raise ValueError("judgment_held=True requires a non-empty hold_reason")
        return self


class MatchReport(Contract):
    report_id: NonBlank
    match_id: NonBlank
    pipeline_version: NonBlank
    cache_key: NonBlank
    scenes: list[SceneReport]
    warnings: list[StrictStr] = Field(default_factory=list)
    is_synthetic_validation: StrictBool = False
    schema_version: StrictStr = SCHEMA_VERSION

"""녹화 장면용 규칙. 화면에 보인 인원과 본인 체력만으로 말할 수 있는 상황만 다룬다.

기준값은 검수 전 실험값이다. 정답 장면으로 조정하기 전에는 신뢰도를 low 로 둔다.
적이 화면에 보이지 않으면 위협을 확인할 수 없으므로 보류한다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from chronos.schemas import (
    AlternativeAction,
    AnalysisEvidence,
    ConfidenceLevel,
    Evidence,
    FeatureSet,
    Scene,
)

LOW_HEALTH = 0.35
RAPID_DROP = 0.30

HOLD_SCREEN = "screen_unavailable"
HOLD_NO_ENEMY_ON_SCREEN = "no_enemy_on_screen"
HOLD_NO_CLEAR_RISK = "no_clear_risk"

SCREEN_LIMIT = "인원은 화면에 보인 수이며 화면 밖과 시야 밖 챔피언은 포함하지 않음"
OUTCOME_LIMIT = "대안 행동의 실제 결과는 관측되지 않음"


@dataclass(frozen=True)
class Action:
    effect: str
    conditions: tuple[str, ...]
    tradeoffs: tuple[str, ...]


ACTIONS = {
    "disengage": Action(
        "추가 피해를 피할 가능성",
        ("안전한 퇴로가 있어야 함",),
        ("주변 자원이나 오브젝트를 포기할 수 있음",),
    ),
    "wait_for_allies": Action(
        "보인 인원 차이를 줄일 가능성",
        ("합류할 수 있는 아군이 있어야 함", "기다릴 안전한 위치가 있어야 함"),
        ("상대에게 주도권을 내줄 수 있음",),
    ),
    "keep_distance": Action(
        "교전에 남으면서 받는 피해를 줄일 가능성",
        ("상대 사거리 밖에서 도울 수단이 있어야 함",),
        ("줄 수 있는 피해가 줄어듦",),
    ),
}

# 신호마다 먼저 검토할 대안. 여러 신호가 겹치면 앞 신호의 대안이 먼저다
SIGNAL_ACTIONS = {
    "low_health": ("disengage", "keep_distance"),
    "rapid_drop": ("disengage", "keep_distance"),
    "outnumbered": ("wait_for_allies", "disengage"),
}


def find_signals(features: Mapping[str, object]) -> dict[str, str]:
    """성립한 신호 → 한국어 설명. 적이 화면에 있을 때만 부른다."""
    ally, enemy = features["screen_ally_count"], features["screen_enemy_count"]
    ratio, drop = features["self_health_ratio"], features["self_health_drop"]
    out = {}
    if ratio is not None and ratio <= LOW_HEALTH:
        out["low_health"] = f"내 체력 {ratio:.0%}"
    if drop is not None and drop >= RAPID_DROP:
        out["rapid_drop"] = f"최근 4초 사이 체력 {drop:.0%}p 감소"
    if enemy > ally:
        out["outnumbered"] = f"화면에 보인 적 {enemy}명, 아군 {ally}명(본인 포함)"
    return out


def cited_ids(
    signals: Mapping[str, str], evidence: Mapping[str, Evidence], used: list[str]
) -> list[str]:
    """신호를 실제로 뒷받침하는 근거만. 적이 보인다는 관측은 항상 필요하다."""
    needed = {"screen_enemy_count"}
    if "low_health" in signals or "rapid_drop" in signals:
        needed.add("self_health_ratio")
    return [i for i in used if needed & set(evidence[i].payload)]


def analyze_session_scene(
    scene: Scene, features: FeatureSet, evidence: Mapping[str, Evidence]
) -> AnalysisEvidence:
    limits = [OUTCOME_LIMIT, SCREEN_LIMIT]
    limits += [f"{k} 미확보 ({v})" for k, v in sorted(features.missing_reasons.items())]
    values = features.features
    signals: dict[str, str] = {}
    hold = None
    if values["screen_enemy_count"] is None:
        hold = HOLD_SCREEN
    elif values["screen_enemy_count"] == 0:
        hold = HOLD_NO_ENEMY_ON_SCREEN
    else:
        signals = find_signals(values)
        if not signals:
            hold = HOLD_NO_CLEAR_RISK

    cited = cited_ids(signals, evidence, features.evidence_ids) if signals else []
    order = list(dict.fromkeys(a for s in signals for a in SIGNAL_ACTIONS[s]))
    why = ", ".join(signals.values())
    return AnalysisEvidence(
        scene_id=scene.scene_id,
        decision_ms=scene.decision_ms,
        observed_action_label="unknown",
        observed_action_evidence_ids=[],
        observed_outcome_label=None,
        observed_outcome_evidence_ids=[],
        alternatives=[
            AlternativeAction(
                action=a,
                why=why,
                expected_effect=ACTIONS[a].effect,
                conditions=list(ACTIONS[a].conditions),
                tradeoffs=list(ACTIONS[a].tradeoffs),
                confidence=ConfidenceLevel.LOW,
                evidence_ids=cited,
            )
            for a in order
        ],
        judgment_held=hold is not None,
        hold_reason=hold,
        limitations=limits,
        feature_evidence_ids=list(features.evidence_ids),
    )

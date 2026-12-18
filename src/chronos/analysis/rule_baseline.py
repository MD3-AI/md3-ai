"""규칙 기반 상황 판단 (A 담당, 1주차 최소 버전).

한 줄 요약:
  "근거가 충분하면 대안을 2개 이상 내고, 부족하면 이유를 붙여 판단을 보류한다."

1주차 규칙은 딱 하나다: "관측으로 확인된 수적 열세"
  - 보인 적 수 > 근처 아군 수  →  대안 2개 (아군 합류 대기, 후퇴)
  - 그 외                      →  판단 보류

왜 "보인 적 수 ≤ 아군 수"일 때도 보류하나?
  보인 적 수는 "최소한 이만큼은 있었다"는 값이다. 안 보이는 적이 더 있을 수 있다.
  그래서 "적이 더 많다"는 확실히 말할 수 있지만,
  "우리가 더 많다(유리하다)"는 관측만으로 말할 수 없다.
  설계서 원칙: "미검출은 적이 없다는 증거로 쓰지 않는다."

이 모듈이 하지 않는 것:
  - 문장 다듬기, 리포트 만들기 (B의 agents/ 담당)
  - 확률 계산 (검증된 모델이 없으므로 probability는 항상 None)
"""

from __future__ import annotations

from collections.abc import Mapping

from chronos.schemas import (
    AlternativeAction,
    AnalysisEvidence,
    ConfidenceLevel,
    Evidence,
    FeatureSet,
    Scene,
)

# 판단 보류 이유 (리포트·테스트에서 같은 문자열을 쓰도록 상수로 둔다)
HOLD_VISION_UNAVAILABLE = "vision_unavailable"
HOLD_NO_ENEMY_OBSERVATION = "insufficient_eligible_enemy_observation"
HOLD_NO_ALLY_OBSERVATION = "insufficient_eligible_ally_observation"
HOLD_ENEMY_COUNT_LOWER_BOUND = "enemy_count_is_lower_bound"

# 모든 리포트에 붙는 한계 문구
LIMITATION_COUNTERFACTUAL = "대안 행동의 실제 결과는 관측되지 않음"
LIMITATION_ENEMY_LOWER_BOUND = "적 인원은 관측된 수(최소값)이며 실제 수보다 적을 수 있음"

# 규칙 기반 판단의 신뢰 수준 상한.
# 규칙의 기준값이 아직 실제 데이터로 검증되지 않았으므로 "high"는 주지 않는다.
RULE_CONFIDENCE_CAP = ConfidenceLevel.MEDIUM

# 신뢰 수준 순서 (낮은 것 → 높은 것). 여러 근거 중 가장 낮은 품질을 고를 때 쓴다.
_CONFIDENCE_ORDER = [
    ConfidenceLevel.UNKNOWN,
    ConfidenceLevel.LOW,
    ConfidenceLevel.MEDIUM,
    ConfidenceLevel.HIGH,
]


def analyze_scene(
    scene: Scene,
    features: FeatureSet,
    evidence_by_id: Mapping[str, Evidence],
) -> AnalysisEvidence:
    """장면 하나를 규칙으로 판단해 AnalysisEvidence를 만든다.

    scene:          분석할 장면
    features:       build_scene_features()가 만든 특징
    evidence_by_id: 이 장면의 모든 근거 (실제 행동·결과를 찾는 데 쓴다)
    """
    observed_action_label, action_ids = _find_observed(scene, evidence_by_id, key="action")
    outcome_label, outcome_ids = _find_observed(scene, evidence_by_id, key="outcome")

    ally = features.features.get("nearby_ally_count")
    enemy = features.features.get("nearby_enemy_count_observed")

    limitations = [LIMITATION_COUNTERFACTUAL]
    # 못 구한 특징은 이유와 함께 한계에 적는다. (리포트에서 "왜 판단을 못 했는지" 설명용)
    for name, reason in sorted(features.missing_reasons.items()):
        limitations.append(f"{name} 미확보 ({reason})")

    hold_reason = _decide_hold_reason(features, ally, enemy)

    alternatives: list[AlternativeAction] = []
    if hold_reason is None:
        # 여기 왔다는 건 ally, enemy 둘 다 있고 "보인 적 수 > 아군 수"라는 뜻.
        limitations.append(LIMITATION_ENEMY_LOWER_BOUND)
        alternatives = _alternatives_for_outnumbered(features, evidence_by_id, ally, enemy)
    elif hold_reason == HOLD_ENEMY_COUNT_LOWER_BOUND:
        limitations.append(LIMITATION_ENEMY_LOWER_BOUND)

    return AnalysisEvidence(
        scene_id=scene.scene_id,
        decision_ms=scene.decision_ms,
        observed_action_label=observed_action_label,
        observed_action_evidence_ids=action_ids,
        observed_outcome_label=outcome_label,
        observed_outcome_evidence_ids=outcome_ids,
        alternatives=alternatives,
        judgment_held=hold_reason is not None,
        hold_reason=hold_reason,
        limitations=limitations,
        feature_evidence_ids=list(features.evidence_ids),
    )


def _decide_hold_reason(
    features: FeatureSet,
    ally: object,
    enemy: object,
) -> str | None:
    """판단을 보류해야 하면 이유를, 판단할 수 있으면 None을 돌려준다."""
    # 1) 비전 자체가 없다 (영상 없음, 설정 불일치 등)
    if not features.availability.get("vision", False):
        return HOLD_VISION_UNAVAILABLE
    # 2) 쓸 수 있는 적 관측이 없다 (관전자만 봤거나, 늦게 보였거나, 너무 오래됐거나)
    if enemy is None:
        return HOLD_NO_ENEMY_OBSERVATION
    # 3) 쓸 수 있는 아군 관측이 없다
    if ally is None:
        return HOLD_NO_ALLY_OBSERVATION
    # 4) 보인 적이 아군보다 많지 않다 → 안 보이는 적이 있을 수 있어 유불리를 말할 수 없다
    if not (isinstance(enemy, (int, float)) and isinstance(ally, (int, float))):
        return HOLD_NO_ENEMY_OBSERVATION
    if enemy <= ally:
        return HOLD_ENEMY_COUNT_LOWER_BOUND
    return None


def _alternatives_for_outnumbered(
    features: FeatureSet,
    evidence_by_id: Mapping[str, Evidence],
    ally: object,
    enemy: object,
) -> list[AlternativeAction]:
    """수적 열세가 관측된 장면의 대안 2개를 만든다. 근거는 특징을 뽑을 때 쓴 근거 그대로."""
    cited = list(features.evidence_ids)
    confidence = _confidence_from_evidence(cited, evidence_by_id)
    situation = f"관측된 적 {enemy}명 vs 근처 아군 {ally}명"

    return [
        AlternativeAction(
            action="wait_for_allies",
            why=f"{situation}. 아군이 합류하면 확인된 인원 열세를 줄일 수 있음",
            expected_effect="교전 손실 위험을 줄일 가능성",
            conditions=["합류 가능한 아군이 있어야 함", "기다릴 안전한 위치가 있어야 함"],
            tradeoffs=["상대에게 주도권이나 오브젝트를 내줄 수 있음"],
            confidence=confidence,
            evidence_ids=cited,
        ),
        AlternativeAction(
            action="disengage",
            why=f"{situation}. 열세 상황에서 노출을 줄일 수 있음",
            expected_effect="추가 손실을 피할 가능성",
            conditions=["안전한 퇴로가 있어야 함"],
            tradeoffs=["주변 자원이나 오브젝트를 포기해야 할 수 있음"],
            confidence=confidence,
            evidence_ids=cited,
        ),
    ]


def _confidence_from_evidence(
    evidence_ids: list[str],
    evidence_by_id: Mapping[str, Evidence],
) -> ConfidenceLevel:
    """인용한 근거 중 가장 낮은 품질을 신뢰 수준으로 쓰되, 규칙 상한(medium)을 넘지 않는다."""
    qualities = [evidence_by_id[eid].quality for eid in evidence_ids if eid in evidence_by_id]
    if not qualities:
        return ConfidenceLevel.UNKNOWN
    lowest = min(qualities, key=_CONFIDENCE_ORDER.index)
    return min(lowest, RULE_CONFIDENCE_CAP, key=_CONFIDENCE_ORDER.index)


def _find_observed(
    scene: Scene,
    evidence_by_id: Mapping[str, Evidence],
    *,
    key: str,
) -> tuple[str, list[str]] | tuple[str | None, list[str]]:
    """장면 구간 안에서 실제 행동(key="action") 또는 실제 결과(key="outcome") 근거를 찾는다.

    실제 행동·결과는 "무슨 일이 있었나"를 설명하는 용도라서 판단 시점 이후 정보여도 괜찮다.
    여러 개면 가장 이른 것을 쓴다. 없으면 행동은 "unknown", 결과는 None.
    """
    matches = sorted(
        (
            ev
            for ev in evidence_by_id.values()
            if ev.scene_id == scene.scene_id
            and key in ev.payload
            and scene.start_ms <= ev.observed_at_ms <= scene.end_ms
        ),
        key=lambda ev: ev.observed_at_ms,
    )
    if not matches:
        return ("unknown", []) if key == "action" else (None, [])
    first = matches[0]
    return str(first.payload[key]), [first.evidence_id]

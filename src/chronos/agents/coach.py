"""종료된 경기의 판단 시점에 표시할 코칭 카드. 사후 결과는 입력 문장에 쓰지 않는다."""

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict

from chronos.analysis import (
    HOLD_ENEMY_COUNT_LOWER_BOUND,
    HOLD_NO_ALLY_OBSERVATION,
    HOLD_NO_ENEMY_OBSERVATION,
    HOLD_VISION_UNAVAILABLE,
)
from chronos.analysis.session_rules import (
    HOLD_NO_CLEAR_RISK,
    HOLD_NO_ENEMY_ON_SCREEN,
    HOLD_SCREEN,
    find_signals,
)
from chronos.schemas import (
    ConfidenceLevel,
    Evidence,
    FeatureSet,
    SceneReport,
    validate_scene_report_evidence,
)

HOLD_TEXT = {
    HOLD_NO_ENEMY_OBSERVATION: "이 시점에 플레이어가 확인할 수 있었던 적 인원이 불분명해요. 적이 없다고 가정하지 마세요.",
    HOLD_NO_ALLY_OBSERVATION: "근처 아군 수를 확인할 수 없어 합류 가능한 인원을 비교하기 어려워요.",
    HOLD_VISION_UNAVAILABLE: "사용할 수 있는 영상 관측값이 없어 양 팀의 위치와 인원을 비교할 수 없어요.",
    HOLD_ENEMY_COUNT_LOWER_BOUND: "화면에 보인 적은 전체 인원의 일부일 수 있어요. 인원 우세를 단정하기 어려워요.",
}
ACTIONS = {"wait_for_allies": "아군 합류 기다리기", "disengage": "안전한 쪽으로 빠지기"}
SESSION_ACTIONS = {**ACTIONS, "keep_distance": "거리를 두고 싸우기"}
SESSION_HOLD_TEXT = {
    HOLD_SCREEN: "판단 직전 화면에서 내 주변 인원을 확인할 수 없어 판단을 보류해요.",
    HOLD_NO_ENEMY_ON_SCREEN: "판단 직전 화면에 적이 보이지 않았어요. 적이 없었다는 뜻은 아니에요.",
    HOLD_NO_CLEAR_RISK: "화면과 체력 기록만으로는 뚜렷한 위험 신호를 찾지 못했어요.",
}
ZONES = {"river": "강가", "dragon_pit": "드래곤 둥지"}


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    title: str
    conditions: list[str]
    benefit: str
    tradeoffs: list[str]
    confidence: ConfidenceLevel
    evidence_ids: list[str]


class CoachingCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene_id: str
    decision_ms: int
    location: str
    participants: list[int]
    mode: Literal["hold", "compare"]
    message: str
    choices: list[Choice]
    source: Literal["rule_baseline"] = "rule_baseline"

    def render(self) -> str:
        minutes, seconds = divmod(self.decision_ms // 1000, 60)
        label = "판단 보류" if self.mode == "hold" else f"대안 {len(self.choices)}개"
        lines = [
            f"\n[{minutes:02d}:{seconds:02d} · {self.location}] {label}",
            self.message,
        ]
        for idx, choice in enumerate(self.choices, 1):
            confidence = {
                "low": "낮음",
                "medium": "보통",
                "high": "높음",
                "unknown": "확인 불가",
            }[choice.confidence.value]
            lines.extend(
                [
                    f"  {idx}. {choice.title}",
                    "     조건  " + " / ".join(choice.conditions),
                    f"     기대  {choice.benefit}",
                    "     부담  " + " / ".join(choice.tradeoffs),
                    f"     근거  {', '.join(choice.evidence_ids)} · 신뢰도 {confidence}",
                ]
            )
        return "\n".join(lines)


def build_card(
    report: SceneReport, features: FeatureSet, evidence: Mapping[str, Evidence]
) -> CoachingCard:
    """현재 지원하는 수적 열세 규칙만 설명하고 다른 상황은 보류한다."""
    if (report.scene_id, report.decision_ms) != (features.scene_id, features.cutoff_ms):
        raise ValueError("장면 또는 판단 시점 불일치")
    violations = validate_scene_report_evidence(report, evidence)
    if violations:
        raise ValueError(violations)
    base = {
        "scene_id": report.scene_id,
        "decision_ms": report.decision_ms,
        "location": ZONES.get(report.where, "위치 미확인"),
        "participants": report.whose_action,
    }

    def hold(reason: str) -> CoachingCard:
        return CoachingCard(**base, mode="hold", message=reason, choices=[])

    if report.judgment_held:
        return hold(
            HOLD_TEXT.get(report.hold_reason, "현재 근거로는 대안을 비교하기 어려워요.")
        )

    keys = ("nearby_ally_count", "nearby_enemy_count_observed")
    ally, enemy = (features.features.get(k) for k in keys)
    if type(ally) is not int or type(enemy) is not int or ally < 0 or enemy <= ally:
        return hold("관측한 인원만으로 수적 열세를 확인할 수 없어요.")
    choices = []
    for alt in report.alternatives:
        if alt.action not in ACTIONS or not alt.conditions or not alt.tradeoffs:
            continue
        # 카드에 표시하는 두 숫자가 해당 대안의 실제 인용 근거에 있는지 대조한다.
        cited = [evidence[k] for k in alt.evidence_ids if k in features.evidence_ids]
        for key, count in zip(keys, (ally, enemy), strict=True):
            if not any(
                type(ev.payload.get(key)) is int and ev.payload[key] == count
                for ev in cited
            ):
                return hold(
                    "인원 수와 원본 근거를 대조할 수 없어 대안 제시를 보류해요."
                )
        choices.append(
            Choice(
                action=alt.action,
                title=ACTIONS[alt.action],
                conditions=alt.conditions,
                benefit=alt.expected_effect,
                tradeoffs=alt.tradeoffs,
                confidence=alt.confidence,
                evidence_ids=alt.evidence_ids,
            )
        )
    if len({item.action for item in choices}) < 2:
        return hold("실행 조건과 부담을 비교할 수 있는 대안이 두 가지 미만이에요.")
    return CoachingCard(
        **base,
        mode="compare",
        choices=choices,
        message=f"근처 아군은 {ally}명이고 확인된 적은 최소 {enemy}명이에요. 아군이 합류할 때까지 안전하게 기다릴 수 있을까요? 퇴로도 함께 확인하세요.",
    )


def build_session_card(
    report: SceneReport, features: FeatureSet, evidence: Mapping[str, Evidence]
) -> CoachingCard:
    """녹화 장면 카드. 문장의 숫자는 인용한 근거에 같은 값이 있을 때만 쓴다."""
    if (report.scene_id, report.decision_ms) != (features.scene_id, features.cutoff_ms):
        raise ValueError("장면 또는 판단 시점 불일치")
    violations = validate_scene_report_evidence(report, evidence)
    if violations:
        raise ValueError(violations)
    base = {
        "scene_id": report.scene_id,
        "decision_ms": report.decision_ms,
        "location": "위치 미확인",
        "participants": report.whose_action,
    }
    if report.judgment_held:
        text = SESSION_HOLD_TEXT.get(
            report.hold_reason, "현재 근거로는 대안을 비교하기 어려워요."
        )
        return CoachingCard(**base, mode="hold", message=text, choices=[])

    values = features.features
    cited = [evidence[i].payload for i in report.alternatives[0].evidence_ids]
    signals = find_signals(values)
    names = {
        "low_health": ("self_health_ratio",),
        "rapid_drop": ("self_health_drop",),
        "outnumbered": ("screen_ally_count", "screen_enemy_count"),
    }
    for signal in signals:
        for key in names[signal]:
            if not any(p.get(key) == values[key] for p in cited):
                raise ValueError(f"근거와 다른 값: {key}")
    return CoachingCard(
        **base,
        mode="compare",
        message=", ".join(signals.values())
        + ". 화면에 보인 정보만 기준이에요. 이때 고를 수 있었던 행동을 비교해 보세요.",
        choices=[
            Choice(
                action=alt.action,
                title=SESSION_ACTIONS[alt.action],
                conditions=alt.conditions,
                benefit=alt.expected_effect,
                tradeoffs=alt.tradeoffs,
                confidence=alt.confidence,
                evidence_ids=alt.evidence_ids,
            )
            for alt in report.alternatives
        ],
    )

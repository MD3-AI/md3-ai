"""장면 결과를 무엇이 만들었는지: 규칙, 모델, 모델 실패 뒤의 고정 문장, 판단 보류."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from chronos.analysis import (
    HOLD_ENEMY_COUNT_LOWER_BOUND,
    HOLD_NO_ALLY_OBSERVATION,
    HOLD_NO_ENEMY_OBSERVATION,
    HOLD_VISION_UNAVAILABLE,
)

HOLDS = {
    HOLD_VISION_UNAVAILABLE: "no_video",
    HOLD_NO_ENEMY_OBSERVATION: "insufficient_evidence",
    HOLD_NO_ALLY_OBSERVATION: "insufficient_evidence",
    HOLD_ENEMY_COUNT_LOWER_BOUND: "insufficient_evidence",
}


class Provenance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene_id: str
    output_source: Literal["rule", "model", "fallback"]
    # 판단을 보류한 까닭. 보류는 실패가 아니라 결과다
    hold_category: str | None = None
    hold_reason: str | None = None
    # 모델을 불렀지만 고정 문장을 쓴 까닭
    fallback_reason: Literal["model_unavailable", "validation_failed"] | None = None
    # 모델을 부르지 않은 까닭
    model_skipped: Literal["judgment_held", "not_configured", "not_recorded"] | None = (
        None
    )
    model: str | None = None
    prompt_version: str | None = None
    detail: list[str] = []


def describe(
    scene: Mapping[str, Any], card: Mapping[str, Any], note: Mapping[str, Any] | None
) -> Provenance:
    base = {"scene_id": scene["scene_id"]}
    if card["mode"] == "hold":
        reason = scene.get("hold_reason")
        return Provenance(
            **base,
            output_source="rule",
            hold_category=HOLDS.get(reason, "insufficient_evidence"),
            hold_reason=reason or "card_checks_failed",
            model_skipped="judgment_held",
        )
    if note is None:  # 설명 단계가 생기기 전에 저장한 분석
        return Provenance(**base, output_source="rule", model_skipped="not_recorded")
    used = {"model": note.get("model"), "prompt_version": note.get("prompt_version")}
    if note["source"] == "llm":
        return Provenance(**base, output_source="model", **used)
    warning = note.get("warning")
    if warning:
        failed = warning.startswith("llm_failed")
        return Provenance(
            **base,
            output_source="fallback",
            fallback_reason="model_unavailable" if failed else "validation_failed",
            detail=[warning] if failed else list(note.get("violations") or []),
            **used,
        )
    return Provenance(**base, output_source="rule", model_skipped="not_configured")


def describe_run(state: Mapping[str, Any], report: Mapping[str, Any] | None):
    """저장된 실행 기록에서 계산하므로 예전 분석에도 쓸 수 있다."""
    notes = {n["scene_id"]: n for n in state.get("explanations") or []}
    cards = {c["scene_id"]: c for c in state.get("coaching") or []}
    return [
        describe(s, cards[s["scene_id"]], notes.get(s["scene_id"]))
        for s in (report or {}).get("scenes", [])
        if s["scene_id"] in cards
    ]

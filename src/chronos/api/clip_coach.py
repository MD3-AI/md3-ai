"""본인 시점 영상에서 직접 답한 상황만 로컬 코치에 전달한다."""

from threading import BoundedSemaphore
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from chronos.agents.coach import Choice, CoachingCard
from chronos.agents.priority import select_order
from chronos.api.video import local_only

router = APIRouter(dependencies=[Depends(local_only)])
MODEL = "qwen3:8b"
slot = BoundedSemaphore(1)
SCENARIOS = {
    "engage": ("drop", "먼저 진입", ("아군 합류 가능", "아군 합류 불확실")),
    "ambush": (
        "drop",
        "상대가 먼저 공격",
        ("접촉 전 적을 놓침", "이미 피해를 받고 있음"),
    ),
    "farm": (
        "low",
        "라인 정리",
        ("웨이브 포기 가능", "포탑 근처에서 안전하게 정리 가능"),
    ),
    "objective": ("low", "오브젝트 대기", ("귀환할 시간 충분", "교전 임박")),
}
DRILLS = {
    "allies": "진입 직전 화면을 멈추고 바로 도와줄 수 있는 아군을 짚어 보세요.",
    "exit": "직전 화면에서 사용 가능한 이동기가 있었는지 확인하고 빠질 방향을 정해 보세요.",
    "vision": "위험 구간에 들어가기 직전 마지막으로 적을 본 지점과 시야가 없는 길을 구분해 보세요.",
    "recall": "귀환을 시작할 수 있었던 가장 이른 안전한 지점을 찾아보세요.",
    "wave": "한 웨이브를 더 먹기 위해 노출되는 시간과 포기할 미니언 수를 비교해 보세요.",
    "timer": "귀환과 복귀 시간을 합쳐 다음 오브젝트까지 남은 시간과 비교해 보세요.",
    "pressure": "교전 시작 직전 팀에 자신의 체력 상황을 알릴 수 있던 순간을 찾아보세요.",
    "range": "미니언을 치기 전 상대가 진입할 수 있는 거리와 포탑의 보호 범위를 비교하세요.",
    "timing": "첫 스킬을 쓰기 전 아군과 동시에 공격할 수 있었던 시점을 찾아보세요.",
    "cover": "처음 피해를 받은 순간 안전한 지형으로 이동하는 가장 짧은 경로를 짚어 보세요.",
    "route": "적을 마지막으로 본 뒤 안전한 우회 경로를 고를 수 있었는지 확인하세요.",
    "kite": "추격을 멈추고 아군 쪽으로 돌아설 마지막 지점을 찾아보세요.",
}
CANDIDATES = {
    "engage": {"safe": ("allies", "timing"), "risk": ("exit", "kite")},
    "ambush": {"safe": ("vision", "route"), "risk": ("cover", "exit")},
    "farm": {"safe": ("recall", "wave"), "risk": ("range", "vision")},
    "objective": {"safe": ("timer", "recall"), "risk": ("pressure", "allies")},
}


class ClipScene(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start: int = Field(ge=0, le=86400)
    kind: Literal["drop", "low"]
    answer: Literal["engage", "ambush", "farm", "objective"]
    context: Literal["safe", "risk", "unknown"]


@router.post("/coach/clip")
def review_clip(scene: ClipScene):
    kind, answer, details = SCENARIOS[scene.answer]
    if scene.kind != kind:
        raise HTTPException(422, "장면과 답변이 일치하지 않습니다.")
    if scene.context == "unknown":
        return {"mode": "hold", "first": None}
    if not slot.acquire(blocking=False):
        raise HTTPException(429, "다른 장면을 검토 중입니다.")
    try:
        sid = f"clip_{scene.start}_{kind}_{scene.answer}_{scene.context}"
        detail = details[int(scene.context == "risk")]
        card = CoachingCard(
            scene_id=sid,
            decision_ms=scene.start * 1000,
            location="미확인",
            participants=[],
            mode="compare",
            message=f"사용자 회상 기준 {answer}, {detail}. 해당 조건에 맞는 항목을 먼저 검토.",
            choices=[
                Choice(
                    action=action,
                    title=DRILLS[action],
                    conditions=[detail],
                    benefit="",
                    tradeoffs=[],
                    confidence="low",
                    evidence_ids=["user_answer"],
                )
                for action in CANDIDATES[scene.answer][scene.context]
            ],
        )
        ordered, trace = select_order(card, MODEL)
        drill = ordered.choices[0]
        return {
            "drill": drill.title,
            "mode": trace["mode"],
            "trace": trace,
            "compare": [item.title for item in card.choices]
            if "order_sensitive" in trace["warnings"]
            else [],
        }
    finally:
        slot.release()

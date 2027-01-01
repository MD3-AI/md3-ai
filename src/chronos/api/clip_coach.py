"""영상 복기 코치.

- /coach/clip: 사용자가 답한 상황에 맞는 연습 과제를 고른다. 영상은 보지 않는다.
- /coach/measure: 브라우저가 보낸 화면에서 보인 인원과 체력만 잰다.
- /coach/analyze: 브라우저가 보낸 화면 여러 장을 이 PC 에서 재고 로컬 모델이 분석한다.
  화면은 메모리에서만 쓰고 저장하거나 외부로 보내지 않는다.
"""

import base64
import binascii
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Literal

import cv2
import numpy as np
from dotenv import dotenv_values
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from chronos.agents.coach import Choice, CoachingCard
from chronos.agents.llm import OllamaClient, client_from_env
from chronos.agents.priority import select_order
from chronos.agents.scene_analyst import analyze_scene
from chronos.api.video import local_only
from chronos.features.clip_facts import ClipFacts, Snapshot, build_clip_facts, snapshot
from chronos.paths import ROOT, artifact_root, project_path
from chronos.schemas import CaptureMode
from chronos.vision.onnx_health_bars import OnnxScreenBarDetector
from chronos.vision.yolo_health_bars import RuleScreenBarDetector, ScreenBarDetector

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


HP_MODEL_KEY = "CHRONOS_HP_MODEL"
VIEWS = {
    "live": CaptureMode.POV_RECORDING,
    "team": CaptureMode.TEAM_FOG_REPLAY,
    "all": CaptureMode.OBSERVER_REPLAY,
    "unknown": CaptureMode.UNKNOWN,
}
MAX_SIDE = 4096


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    at_ms: int = Field(ge=0, le=86_400_000)
    jpeg: Annotated[str, Field(min_length=100, max_length=2_000_000)]


class Moment(BaseModel):
    """영상 시각과 어떤 화면인지. 저장된 녹화는 서버가 화면을 직접 꺼낸다."""

    model_config = ConfigDict(extra="forbid", strict=True)
    decision_ms: int = Field(ge=0, le=86_400_000)
    view: Literal["live", "team", "all", "unknown"]
    team: Literal["blue", "red"] | None = None


class ClipMoment(Moment):
    shots: list[Shot] = Field(min_length=1, max_length=24)


@lru_cache(maxsize=1)
def bar_detector() -> ScreenBarDetector:
    """학습한 모델이 있으면 쓰고, 없으면 색 규칙으로 찾는다."""
    value = os.getenv(HP_MODEL_KEY) or dotenv_values(ROOT / ".env").get(HP_MODEL_KEY)
    path = (
        project_path(value) if value else artifact_root() / "vision/models/hp_bars.onnx"
    )
    return (
        OnnxScreenBarDetector(Path(path)) if path.is_file() else RuleScreenBarDetector()
    )


def scene_model():
    return client_from_env() or OllamaClient(MODEL)


def decode(jpeg: str) -> np.ndarray:
    try:
        data = np.frombuffer(base64.b64decode(jpeg, validate=True), np.uint8)
        image = cv2.imdecode(data, cv2.IMREAD_COLOR)
    except (binascii.Error, ValueError, cv2.error) as exc:
        raise HTTPException(422, "화면을 읽을 수 없습니다.") from exc
    if image is None or not 320 <= max(image.shape[:2]) <= MAX_SIDE:
        raise HTTPException(422, "화면을 읽을 수 없습니다.")
    return image


@contextmanager
def one_at_a_time():
    if not slot.acquire(blocking=False):
        raise HTTPException(429, "다른 장면을 검토 중입니다.")
    try:
        yield
    finally:
        slot.release()


def read_moment(
    moment: Moment, images: Iterable[tuple[int, np.ndarray]]
) -> tuple[ClipFacts, dict]:
    """(영상 시각, 화면) 여러 장을 시각 순으로 받아 재서 사실 목록과 응답에 담을 값을 만든다. 언어 모델은 쓰지 않는다."""
    mode = VIEWS[moment.view]
    if mode is not CaptureMode.POV_RECORDING and moment.team is None:
        raise HTTPException(422, "리플레이 화면은 우리 팀 색을 골라야 합니다.")
    try:
        detector = bar_detector()
    except (OSError, ValueError, cv2.error) as exc:
        raise HTTPException(503, "체력바 모델 파일을 열 수 없습니다.") from exc
    shots: list[Snapshot] = []
    units: list[dict] = []
    for at_ms, image in images:
        shot = snapshot(at_ms, image, detector, mode, moment.team)
        shots.append(shot)
        if at_ms == moment.decision_ms:
            units = placed_units(shot, image)
    facts = build_clip_facts(
        [s for s in shots if s.at_ms <= moment.decision_ms],
        [s for s in shots if s.at_ms > moment.decision_ms],
        scene_id=f"clip_{moment.decision_ms}",
        decision_ms=moment.decision_ms,
        capture_mode=mode,
        detector_name=detector.name,
    )
    return facts, {
        "facts": facts.text(),
        "outcome": facts.outcome,
        "hold_reason": facts.hold_reason,
        "detector": detector.name,
        "rough_detector": isinstance(detector, RuleScreenBarDetector),
        "units": units,
    }


def placed_units(shot: Snapshot, image: np.ndarray) -> list[dict]:
    """멈춘 화면에서 찾은 체력바 위치. 화면 크기에 대한 비율(0~1)로 준다."""
    height, width = image.shape[:2]
    return [
        {
            "side": side,
            "me": u.me,
            "x": u.x / width,
            "y": u.y / height,
            "width": u.size / width,
            "hp": u.hp,
        }
        for side, group in (("us", shot.ours), ("them", shot.theirs))
        for u in group
    ]


def sent_images(moment: ClipMoment) -> Iterator[tuple[int, np.ndarray]]:
    for s in sorted(moment.shots, key=lambda s: s.at_ms):
        yield s.at_ms, decode(s.jpeg)


def video_images(path: Path, decision_ms: int) -> Iterator[tuple[int, np.ndarray]]:
    """판단 6초 전부터 4초 뒤까지 0.5초 간격. 한 번만 이동하고 이어서 읽는다."""
    wanted = [t for k in range(-12, 9) if (t := decision_ms + k * 500) >= 0]
    video = cv2.VideoCapture(str(path))
    try:
        video.set(cv2.CAP_PROP_POS_MSEC, max(0, wanted[0] - 200))
        for at_ms in wanted:
            while True:
                if not video.grab():
                    return  # 영상 끝
                if video.get(cv2.CAP_PROP_POS_MSEC) >= at_ms - 1:
                    break
            ok, image = video.retrieve()
            if ok:
                yield at_ms, image
    finally:
        video.release()


@router.post("/coach/measure")
def measure_clip(moment: ClipMoment):
    """보인 인원과 체력만 잰다. 언어 모델이 없어도 된다."""
    return measure(moment, sent_images(moment))


def measure(moment: Moment, images: Iterable[tuple[int, np.ndarray]]) -> dict:
    with one_at_a_time():
        facts, seen = read_moment(moment, images)
        values = {
            e.evidence_id: {k: v for k, v in e.payload.items() if k != "text"}
            for e in facts.evidence
        }
        return {**seen, "values": values}


@router.post("/coach/analyze")
def analyze_clip(moment: ClipMoment):
    with one_at_a_time():
        facts, seen = read_moment(moment, sent_images(moment))
        try:
            llm = scene_model()
        except ValueError as exc:
            raise HTTPException(503, "언어 모델 설정을 확인하세요.") from exc
        analysis, trace = analyze_scene(facts, llm)
        return {
            **seen,
            "analysis": analysis.model_dump() if analysis else None,
            "trace": trace,
        }

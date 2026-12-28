"""짧은 영상의 화면 여러 장 → 분석에 쓸 사실 목록.

판단 시점까지의 화면과 이후 화면을 따로 다룬다. 이후 화면은 결과를 보여 주는 데만 쓴다.
숫자는 모두 화면에서 잰 추정이다. 화면 밖 챔피언과 체력바가 가려진 챔피언은 모른다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import product
from math import hypot
from statistics import mean, median, median_low
from typing import Literal

import numpy as np

from chronos.schemas import (
    CaptureMode,
    ConfidenceLevel,
    Evidence,
    EvidenceType,
    Visibility,
    check_decision_evidence_eligibility,
)
from chronos.vision.onnx_health_bars import read_fill
from chronos.vision.yolo_health_bars import ScreenBarDetector

NEAR_MS = 2_000  # 판단 직전으로 보는 구간
MIN_FRAMES = 3
HP_GAP = 0.2  # 평균 체력이 이만큼 달라야 차이로 본다
# 리플레이는 화면 맨 위 점수판의 빨간 숫자를 체력바로 잡는 일이 있어 이 높이까지 뺀다.
# 본인 시점은 맨 위에도 진짜 체력바가 있어 빼지 않는다.
REPLAY_TOP_UI = 0.06
VISIBILITY = {
    CaptureMode.POV_RECORDING: Visibility.PLAYER_VISIBLE,
    CaptureMode.TEAM_FOG_REPLAY: Visibility.TEAM_VISIBLE,
    CaptureMode.OBSERVER_REPLAY: Visibility.OBSERVER_ONLY,
    CaptureMode.UNKNOWN: Visibility.UNKNOWN,
}
Numbers = Literal["behind", "even", "ahead"]


@dataclass(frozen=True)
class Unit:
    x: float  # 화면 px
    y: float
    size: float  # 체력바 너비. 해상도가 달라도 거리를 비교하는 단위
    hp: float | None
    me: bool = False


@dataclass(frozen=True)
class Snapshot:
    at_ms: int
    ours: list[Unit]
    theirs: list[Unit]


@dataclass
class ClipFacts:
    evidence: list[Evidence] = field(default_factory=list)
    numbers: Numbers | None = None  # 보인 인원 비교
    health: Numbers | None = None  # 보인 체력 비교
    outcome: list[str] = field(default_factory=list)
    hold_reason: str | None = None

    def text(self) -> dict[str, str]:
        return {e.evidence_id: e.payload["text"] for e in self.evidence}


def snapshot(
    at_ms: int,
    image: np.ndarray,
    detector: ScreenBarDetector,
    capture_mode: CaptureMode,
    my_team: Literal["blue", "red"] | None,
) -> Snapshot:
    """본인 시점은 색이 관계(나·아군·적)이고, 리플레이는 색이 팀(파랑·빨강)이다."""
    ours, theirs = [], []
    live = capture_mode is CaptureMode.POV_RECORDING
    for bar in detector.detect(image):
        x0, y0, x1, y1 = bar.box
        if not live and (y0 + y1) / 2 < REPLAY_TOP_UI * image.shape[0]:
            continue
        unit = Unit(
            (x0 + x1) / 2,
            (y0 + y1) / 2,
            x1 - x0,
            read_fill(image, bar.box),
            live and bar.side == "self",
        )
        mine = bar.side != "enemy"
        if not live and my_team == "red":
            mine = not mine
        (ours if mine else theirs).append(unit)
    return Snapshot(at_ms, ours, theirs)


def _gap(s: Snapshot) -> float | None:
    """가장 가까운 두 팀 챔피언 사이의 거리. 체력바 너비로 나눈 값."""
    if not s.ours or not s.theirs:
        return None
    size = median(u.size for u in [*s.ours, *s.theirs])
    return min(hypot(a.x - b.x, a.y - b.y) for a, b in product(s.ours, s.theirs)) / size


def _middle(values) -> float | None:
    known = [v for v in values if v is not None]
    return median(known) if known else None


def _hp(units: list[Unit], pick) -> float | None:
    known = [u.hp for u in units if u.hp is not None]
    return pick(known) if known else None


def _tens(value: float) -> int:
    return round(value * 10) * 10


def _counts(shots: Sequence[Snapshot]) -> tuple[int, int]:
    return median_low(len(s.ours) for s in shots), median_low(
        len(s.theirs) for s in shots
    )


def _compare(a: float, b: float, margin: float = 0) -> Numbers:
    return "even" if abs(a - b) <= margin else "ahead" if a > b else "behind"


def build_clip_facts(
    before: Sequence[Snapshot],
    after: Sequence[Snapshot],
    *,
    scene_id: str,
    decision_ms: int,
    capture_mode: CaptureMode,
    detector_name: str,
) -> ClipFacts:
    out = ClipFacts()
    # 호출하는 쪽이 잘못 나눠도 판단 이후 화면이 근거로 들어가지 않게 한다
    past = sorted((s for s in before if s.at_ms <= decision_ms), key=lambda s: s.at_ms)
    near = [s for s in past if s.at_ms >= decision_ms - NEAR_MS]
    early = [s for s in past if s.at_ms < decision_ms - 2 * NEAR_MS]

    def add(key: str, text: str, shots: Sequence[Snapshot], **values) -> None:
        out.evidence.append(
            Evidence(
                evidence_id=key,
                match_id="local_clip",
                scene_id=scene_id,
                type=EvidenceType.VISION_OBSERVATION,
                source={
                    "detector": detector_name,
                    "capture_mode": capture_mode.value,
                    "capture_mode_from": "user",
                    "frames_ms": [s.at_ms for s in shots],
                },
                observed_at_ms=shots[-1].at_ms,
                available_at_ms=shots[-1].at_ms,
                visibility=VISIBILITY[capture_mode],
                quality=ConfidenceLevel.LOW,
                payload={"text": text, **values},
            )
        )

    if len(near) < MIN_FRAMES:
        out.hold_reason = "판단 직전 화면이 부족해요. 조금 더 뒤 장면을 골라 주세요."
        return out
    ours, theirs = _counts(near)
    add(
        "count",
        f"판단 직전 화면에 우리 팀 {ours}명, 상대 팀 {theirs}명이 보임",
        near,
        ours=ours,
        theirs=theirs,
    )
    out.numbers = _compare(ours, theirs)

    if len(early) >= MIN_FRAMES:
        was = _counts(early)
        if was != (ours, theirs):
            ago = round((decision_ms - early[0].at_ms) / 1000)
            add(
                "count_change",
                f"약 {ago}초 전에는 우리 팀 {was[0]}명, 상대 팀 {was[1]}명이 보였음",
                early,
                ago=ago,
                ours=was[0],
                theirs=was[1],
            )

    weak = [_middle(_hp(side(s), min) for s in near) for side in _SIDES]
    if ours and theirs and None not in weak:
        low = [_tens(v) for v in weak]
        add(
            "weakest",
            f"화면 속 체력이 가장 낮은 챔피언은 우리 팀 약 {low[0]}%, 상대 팀 약 {low[1]}%",
            near,
            ours=low[0],
            theirs=low[1],
        )
        avg = [_middle(_hp(side(s), mean) for s in near) for side in _SIDES]
        out.health = _compare(avg[0], avg[1], HP_GAP)
        word = {
            "ahead": "우리 팀이 더 많음",
            "behind": "상대 팀이 더 많음",
            "even": "비슷함",
        }[out.health]
        add("health", f"보인 챔피언의 평균 체력은 {word}", near, compare=out.health)

    mine = [next((u.hp for u in s.ours if u.me), None) for s in past]
    now = _middle(mine[-len(near) :])
    if now is not None:
        top = max(v for v in mine if v is not None)
        text = f"내 체력은 약 {_tens(now)}%"
        values = {"now": _tens(now)}
        if top - now >= 0.2:
            text += f"이고 앞서 약 {_tens(top)}%에서 줄었음"
            values["top"] = _tens(top)
        add("my_health", text, past, **values)

    gaps = [_middle(_gap(s) for s in shots) for shots in (early, near)]
    if None not in gaps:
        change = gaps[1] / max(gaps[0], 0.1)
        if change <= 0.7 or change >= 1.4:
            word = "좁아졌음" if change < 1 else "벌어졌음"
            add("gap", f"두 팀 사이의 거리가 {word}", past, ratio=round(change, 2))

    if len(after) >= MIN_FRAMES:
        end = sorted(after, key=lambda s: s.at_ms)[-MIN_FRAMES:]
        a, b = _counts(end)
        out.outcome.append(
            f"약 {round((end[-1].at_ms - decision_ms) / 1000)}초 뒤 화면에는 우리 팀 {a}명, 상대 팀 {b}명이 보임"
        )

    lookup = {e.evidence_id: e for e in out.evidence}
    usable = all(
        check_decision_evidence_eligibility(e, decision_ms, lookup)[0]
        for e in out.evidence
    )
    if not usable:
        out.hold_reason = "당시 우리 팀에게 보이지 않던 적이 섞였을 수 있어, 화면에서 잰 값만 보여 드려요."
    elif capture_mode is CaptureMode.POV_RECORDING and now is None:
        out.hold_reason = "판단 직전 화면에서 내 챔피언을 찾지 못했어요."
    elif not ours or not theirs:
        out.hold_reason = "화면에 두 팀이 함께 보이지 않아 교전 판단을 비교할 수 없어요. 상대가 없었다는 뜻은 아니에요."
    return out


_SIDES = (lambda s: s.ours, lambda s: s.theirs)

"""화면 체력바 탐지기: 규칙과 YOLO 를 같은 방식으로 부른다 (YOLO_MICRO_PLAN 4절).

- Ultralytics 는 기본 의존성이 아니다(AGPL-3.0). YOLO 탐지기를 만들 때만 불러온다.
- 가중치는 로컬 전용이다. 경로는 호출하는 쪽이 넘기며 저장소에 넣지 않는다.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np

from chronos.vision.health_bars import detect_health_bars
from chronos.vision.hp_bar_dataset import CLASSES
from chronos.vision.hp_bar_shapes import Box, box_from_fill

Side = Literal["self", "ally", "enemy"]
SIDES: tuple[Side, ...] = ("self", "ally", "enemy")  # CLASSES 와 같은 순서


@dataclass(frozen=True)
class ScreenBar:
    side: Side
    confidence: float  # 탐지기 점수. 정답 확률로 해석하지 않는다
    box: Box  # 체력바 틀 (화면 px)


class ScreenBarDetector(Protocol):
    name: str  # 결과 재현에 쓰는 탐지기 식별자

    def detect(self, frame_bgr: np.ndarray) -> list[ScreenBar]: ...


def one_self(bars: list[ScreenBar]) -> list[ScreenBar]:
    """나는 한 명이다. 점수가 가장 높은 것만 남긴다."""
    mine = max(
        (b for b in bars if b.side == "self"), key=lambda b: b.confidence, default=None
    )
    return [b for b in bars if b.side != "self" or b is mine]


class RuleScreenBarDetector:
    name = "rule_pov_v1"

    def detect(self, frame_bgr: np.ndarray) -> list[ScreenBar]:
        h, w = frame_bgr.shape[:2]
        return [
            ScreenBar(b.side, 1.0, box_from_fill(b.x, b.y, b.h, w, h))
            for b in detect_health_bars(frame_bgr, scheme="pov")
        ]


class YoloScreenBarDetector:
    def __init__(
        self,
        weights: Path,
        *,
        min_confidence: float = 0.25,
        imgsz: int = 1280,
        device: str | None = None,
        model: Any = None,
    ):
        """model 을 넘기면 가중치를 읽지 않는다 (테스트용)."""
        if model is None:
            if not weights.is_file():
                raise FileNotFoundError(f"가중치 없음: {weights.name}")
            try:
                from ultralytics import YOLO
            except ImportError as exc:
                raise RuntimeError(
                    "YOLO 를 쓰려면 별도 환경에 ultralytics 가 필요합니다."
                ) from exc
            model = YOLO(str(weights))
            digest = hashlib.sha256(weights.read_bytes()).hexdigest()[:12]
            self.name = f"yolo:{digest}:conf{min_confidence}"
        else:
            self.name = "yolo:injected"
        names = dict(model.names)
        if tuple(names.get(i) for i in range(len(names))) != CLASSES:
            raise ValueError(f"가중치의 클래스가 다름: {names}")
        self._model = model
        self._args = {
            "conf": min_confidence,
            "imgsz": imgsz,
            "device": device,
            "agnostic_nms": True,  # 한 체력바가 두 진영으로 잡히지 않게
            "verbose": False,
        }

    def detect(self, frame_bgr: np.ndarray) -> list[ScreenBar]:
        (result,) = self._model.predict(frame_bgr, **self._args)
        rows = result.boxes.data.tolist()  # x0, y0, x1, y1, 점수, 클래스
        return one_self(
            [
                ScreenBar(SIDES[int(c)], float(p), (x0, y0, x1, y1))
                for x0, y0, x1, y1, p, c in rows
            ]
        )

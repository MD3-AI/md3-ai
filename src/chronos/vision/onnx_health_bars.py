"""체력바 YOLO 를 OpenCV 만으로 실행하고, 찾은 체력바의 남은 체력을 읽는다.

Ultralytics·PyTorch 없이 돈다. 모델 파일은 로컬 전용이며 저장소에 넣지 않는다.
만드는 법: scripts/export_hp_bar_onnx.py
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from chronos.vision.hp_bar_shapes import Box
from chronos.vision.yolo_health_bars import SIDES, ScreenBar, one_self

INPUT_W, INPUT_H = 1280, 736
TOP_UI = 0.06  # 위쪽 점수판의 빨간 숫자를 체력바로 잡는 일이 있어 뺀다
# 틀 박스(144×22) 안에서 체력 줄이 차지하는 자리
FILL_X = (34 / 144, 138 / 144)
FILL_Y = (6 / 22, 13 / 22)


class OnnxScreenBarDetector:
    def __init__(self, weights: Path, *, min_confidence: float = 0.35, net: Any = None):
        if net is None:
            data = weights.read_bytes()  # 한글 경로에서도 열리도록 직접 읽는다
            net = cv2.dnn.readNetFromONNX(np.frombuffer(data, np.uint8))
            digest = hashlib.sha256(data).hexdigest()[:12]
            self.name = f"onnx:{digest}:conf{min_confidence}"
        else:
            self.name = "onnx:injected"
        self._net = net
        self._min = min_confidence

    def detect(self, frame_bgr: np.ndarray) -> list[ScreenBar]:
        h, w = frame_bgr.shape[:2]
        k = min(INPUT_W / w, INPUT_H / h)
        nw, nh = round(w * k), round(h * k)
        left, top = (INPUT_W - nw) // 2, (INPUT_H - nh) // 2
        canvas = np.full((INPUT_H, INPUT_W, 3), 114, np.uint8)
        canvas[top : top + nh, left : left + nw] = cv2.resize(frame_bgr, (nw, nh))
        self._net.setInput(cv2.dnn.blobFromImage(canvas, 1 / 255, swapRB=True))
        rows = self._net.forward()[0].T  # 가운데 x, y, 너비, 높이, 클래스별 점수
        if rows.shape[1] != 4 + len(SIDES):
            raise ValueError("체력바 모델의 클래스 수가 다름")
        rows = rows[rows[:, 4:].max(axis=1) >= self._min]
        if not len(rows):
            return []
        scores = rows[:, 4:].max(axis=1)
        sides = rows[:, 4:].argmax(axis=1)
        xywh = rows[:, :4].copy()
        xywh[:, :2] -= xywh[:, 2:] / 2
        # 한 체력바가 두 진영으로 잡히지 않게 클래스 구분 없이 겹친 것을 지운다
        keep = cv2.dnn.NMSBoxes(xywh.tolist(), scores.tolist(), self._min, 0.5)
        bars = []
        for i in np.asarray(keep).reshape(-1):
            x, y, bw, bh = (float(v) for v in xywh[i])
            box = (
                max(0.0, (x - left) / k),
                max(0.0, (y - top) / k),
                min(float(w), (x + bw - left) / k),
                min(float(h), (y + bh - top) / k),
            )
            if (box[1] + box[3]) / 2 >= TOP_UI * h:
                bars.append(ScreenBar(SIDES[int(sides[i])], float(scores[i]), box))
        return one_self(bars)


def read_fill(frame_bgr: np.ndarray, box: Box) -> float | None:
    """체력 줄이 채워진 비율(0~1, 화면 추정). 화면 끝에 잘렸거나 못 읽으면 None."""
    w = frame_bgr.shape[1]
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    if x0 <= 1 or x1 >= w - 1 or bw < 30 or bh < 6:
        return None
    crop = frame_bgr[
        round(y0 + FILL_Y[0] * bh) : max(
            round(y0 + FILL_Y[1] * bh), round(y0 + FILL_Y[0] * bh) + 1
        ),
        round(x0 + FILL_X[0] * bw) : round(x0 + FILL_X[1] * bw),
    ]
    if crop.size == 0:
        return None
    hue, sat, val = cv2.split(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV))
    lit = (sat >= 90) & (val >= 90)
    counts = [
        (lit & area).mean(axis=0) >= 0.5
        for area in (
            (hue >= 88) & (hue <= 115),  # 파랑
            (hue >= 165) | (hue <= 8),  # 빨강
            (hue >= 40) & (hue <= 70),  # 초록
        )
    ]
    # 파랑 체력바 끝의 빨간 조각은 방금 잃은 체력이므로 가장 많은 색만 센다
    columns = max(counts, key=np.count_nonzero)
    if columns.sum() < 2:
        return None
    return float((np.flatnonzero(columns)[-1] + 1) / len(columns))

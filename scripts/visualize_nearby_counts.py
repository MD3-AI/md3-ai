"""탐지 결과와 "근처" 세기를 그림으로 그려서 눈으로 확인하는 스크립트. (A 디버깅용)

무엇을 그리나 (미니맵 영역만 잘라서 3배 확대):
  - 파란/빨간 원:  합성으로 그린 아군/적 아이콘 (탐지기 입력)
  - 네모 박스:     OpenCV 탐지기가 찾은 아이콘. 두꺼운 선 = 근처라서 셈, 얇은 선 = 멀어서 안 셈
  - 숫자:          탐지 점수 (원 모양과 얼마나 비슷한지, 확률 아님)
  - 노란 원:       "근처" 범위 (기준점에서 반지름 0.1)
  - 노란 십자:     기준점
  - 위쪽 글자:     센 결과와 규칙 판단

장면 2개를 그린다:
  1) 직접 만든 예시: 본인 1명 + 근처 적 3명 + 멀리 적 1명
  2) fixture s01의 아이콘 위치: fixture에는 "적 4명"이라고 적혀 있지만 반지름 0.1로 세면 몇 명인지

실행:
  python scripts/visualize_nearby_counts.py
  → artifacts/debug/nearby_counts.png 에 저장 (artifacts/는 git에 안 올라간다)

주의: 모두 합성 데이터다. 실제 LoL 화면이 아니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from chronos.analysis import analyze_scene
from chronos.features import (
    NEARBY_RADIUS_NORM,
    build_scene_features,
    nearby_count_evidence_from_detections,
)
from chronos.schemas import (
    CaptureMode,
    CoordinateSpace,
    Location,
    Scene,
    SceneType,
    VisionResult,
)
from chronos.vision import (
    SyntheticMarker,
    detect_synthetic_markers_opencv,
    load_vision_calibration,
    render_synthetic_minimap_frame,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CALIBRATION_PATH = REPO_ROOT / "configs" / "vision" / "minimap_1080p_default.yaml"
FIXTURE_VISION = REPO_ROOT / "tests" / "fixtures" / "fixture_001_vision_sample.json"
OUTPUT_PATH = REPO_ROOT / "artifacts" / "debug" / "nearby_counts.png"

SCALE = 3  # 미니맵이 280px로 작아서 3배 확대해서 본다
YELLOW = (0, 230, 255)
WHITE = (240, 240, 240)
GREEN = (80, 220, 80)


def draw_panel(title: str, markers: list[SyntheticMarker], scene: Scene) -> np.ndarray:
    """장면 하나를 그려서 이미지(numpy 배열)로 돌려준다."""
    cal = load_vision_calibration(CALIBRATION_PATH)
    roi = cal.minimap_roi

    # 1) 합성 미니맵 그리기 → 2) OpenCV로 탐지
    frame = render_synthetic_minimap_frame(markers, calibration=cal)
    detections, _ = detect_synthetic_markers_opencv(
        frame, calibration=cal, ui_scale=1.0, capture_mode=CaptureMode.TEAM_FOG_REPLAY
    )

    # 3) 근처 세기 → 4) 특징 → 5) 규칙 판단 (테스트와 같은 흐름)
    frame_ms = scene.decision_ms - 500
    vision = VisionResult(
        scene_id=scene.scene_id,
        artifact_id="synthetic_debug",
        capture_mode=CaptureMode.TEAM_FOG_REPLAY,
        calibration_id=cal.calibration_id,
        calibration_matched=True,
        frame_count=1,
        detections_by_time_ms={frame_ms: detections},
        evidence=[],
        is_mock=True,
    )
    counted = nearby_count_evidence_from_detections(scene, vision)
    features = build_scene_features(scene, vision)
    analysis = analyze_scene(scene, features, {ev.evidence_id: ev for ev in counted})
    payload = counted[0].payload if counted else {}
    anchor = payload.get("anchor_xy")

    # --- 여기부터 그림 그리기 ---
    crop = frame[roi.y : roi.y2, roi.x : roi.x2].copy()
    img = cv2.resize(crop, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_NEAREST)

    def to_px(xy: tuple[float, float]) -> tuple[int, int]:
        """미니맵 정규화 좌표(0~1) → 확대된 이미지 픽셀"""
        return round(xy[0] * roi.width * SCALE), round(xy[1] * roi.height * SCALE)

    if anchor is not None:
        ax, ay = to_px((anchor[0], anchor[1]))
        radius_px = round(NEARBY_RADIUS_NORM * roi.width * SCALE)
        cv2.circle(img, (ax, ay), radius_px, YELLOW, 2)
        cv2.drawMarker(img, (ax, ay), YELLOW, cv2.MARKER_CROSS, 18, 2)

    for det in detections:
        x1, y1, x2, y2 = det.bbox_px
        p1 = (int((x1 - roi.x) * SCALE), int((y1 - roi.y) * SCALE))
        p2 = (int((x2 - roi.x) * SCALE), int((y2 - roi.y) * SCALE))
        near = (
            anchor is not None
            and det.center_norm is not None
            and np.hypot(det.center_norm[0] - anchor[0], det.center_norm[1] - anchor[1])
            <= NEARBY_RADIUS_NORM
        )
        color = GREEN if near else WHITE
        cv2.rectangle(img, p1, p2, color, 3 if near else 1)
        cv2.putText(
            img,
            f"{det.confidence:.2f}",
            (p1[0], p1[1] - 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            color,
            1,
            cv2.LINE_AA,
        )

    # 위쪽 설명 띠
    header = np.full((110, img.shape[1], 3), 30, dtype=np.uint8)
    ally = payload.get("nearby_ally_count", "None")
    enemy = payload.get("nearby_enemy_count_observed", "None")
    if analysis.judgment_held:
        verdict = f"HOLD: {analysis.hold_reason}"
    else:
        verdict = "ALT: " + ", ".join(a.action for a in analysis.alternatives)
    lines = [
        title,
        f"detected {len(detections)} | nearby ally={ally} enemy={enemy} | r={NEARBY_RADIUS_NORM}",
        f"anchor={payload.get('anchor', '-')}",
        verdict,
    ]
    for i, text in enumerate(lines):
        cv2.putText(
            header,
            text,
            (8, 24 + i * 24),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            WHITE,
            1,
            cv2.LINE_AA,
        )
    return np.vstack([header, img])


def _scene(scene_id: str, loc: tuple[float, float]) -> Scene:
    return Scene(
        match_id="debug",
        scene_id=scene_id,
        scene_type=SceneType.FIGHT,
        start_ms=590_000,
        decision_ms=600_000,
        end_ms=610_000,
        location=Location(space=CoordinateSpace.MINIMAP_NORMALIZED, x=loc[0], y=loc[1]),
        subject_participant_ids=[1],
    )


def main() -> None:
    # 장면 1: 직접 만든 예시
    panel1 = draw_panel(
        "1) example: self + 3 enemies near + 1 far",
        [
            SyntheticMarker("ally_icon", (0.5, 0.5)),
            SyntheticMarker("enemy_icon", (0.56, 0.5)),
            SyntheticMarker("enemy_icon", (0.5, 0.57)),
            SyntheticMarker("enemy_icon", (0.44, 0.45)),
            SyntheticMarker("enemy_icon", (0.85, 0.2)),
        ],
        _scene("debug_s1", (0.5, 0.5)),
    )

    # 장면 2: fixture s01의 아이콘 위치를 그대로 그려 본다
    fixture = json.loads(FIXTURE_VISION.read_text(encoding="utf-8"))
    dets = fixture["scenes"]["fixture_001_s01"]["detections_by_time_ms"]["1199500"]
    markers = [SyntheticMarker(d["label"], tuple(d["center_norm"])) for d in dets]
    panel2 = draw_panel(
        "2) fixture s01 positions (fixture says enemy=4)",
        markers,
        _scene("debug_s01", (0.42, 0.61)),
    )

    gap = np.full((panel1.shape[0], 12, 3), 0, dtype=np.uint8)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(OUTPUT_PATH), np.hstack([panel1, gap, panel2]))
    print(f"saved: {OUTPUT_PATH}")


if __name__ == "__main__":
    main()

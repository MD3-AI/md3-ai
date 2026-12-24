"""녹화 세션 하나 → 내 사망 장면별 코칭 카드. 결과는 JSON 이며 DB 에는 저장하지 않는다."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from chronos.agents.coach import build_session_card
from chronos.agents.priority import prioritize
from chronos.analysis.session_rules import analyze_session_scene
from chronos.features.session_features import (
    HealthSample,
    build_session_features,
    health_evidence,
)
from chronos.preprocessing.scene_selection import SelectedScene, select_death_scenes
from chronos.preprocessing.synchronizer import SyncResult, synchronize
from chronos.recording.session_format import GAME_EVENTS_FILE, iter_jsonl, load_session
from chronos.schemas import CaptureMode, SceneReport, VerificationStatus
from chronos.vision.screen_observation import observe_screen
from chronos.vision.yolo_health_bars import (
    RuleScreenBarDetector,
    ScreenBarDetector,
    YoloScreenBarDetector,
)

VERSION = "session-0.1"


def read_health(session_dir: Path) -> list[HealthSample]:
    out = []
    path = session_dir / GAME_EVENTS_FILE
    if not path.is_file():
        return out
    for _, row in iter_jsonl(path):
        if row.get("kind") != "self_state" or row.get("game_time_ms") is None:
            continue
        p = row.get("payload") or {}
        now, full = p.get("current_health"), p.get("max_health")
        if type(now) in (int, float) and type(full) in (int, float):
            out.append((row["game_time_ms"], float(now), float(full)))
    return out


def analyze_selected(
    item: SelectedScene,
    sync: SyncResult,
    detector: ScreenBarDetector,
    health: list[HealthSample],
    artifact_id: str,
    video: Path,
    *,
    frames=None,
) -> dict:
    scene = item.scene
    vision = observe_screen(scene, sync, detector, artifact_id, video, frames=frames)
    own = health_evidence(scene, health)
    values = build_session_features(scene, vision, own)
    evidence = {ev.evidence_id: ev for ev in [*vision.evidence, *own]}
    result = analyze_session_scene(scene, values, evidence)
    report = SceneReport(
        match_id=scene.match_id,
        scene_id=scene.scene_id,
        decision_ms=scene.decision_ms,
        whose_action=scene.subject_participant_ids,
        observed_action={"label": "unknown", "evidence_ids": []},
        observed_outcome={"label": None, "evidence_ids": []},
        alternatives=result.alternatives,
        limitations=result.limitations,
        verification_status=VerificationStatus.PASSED,
        pipeline_version=VERSION,
        judgment_held=result.judgment_held,
        hold_reason=result.hold_reason,
    )
    card, trace = prioritize(build_session_card(report, values, evidence))
    return {
        "scene": scene.to_dict(),
        "decision_video_ms": item.decision_video_ms,
        "features": values.to_dict(),
        "evidence": [ev.to_dict() for ev in evidence.values()],
        "report": report.to_dict(),
        "card": card.model_dump(mode="json"),
        "coach_run": trace,
        "warnings": vision.warnings,
    }


def run_session(
    session_dir: Path,
    detector: ScreenBarDetector,
    *,
    champion: str | None = None,
    sync: SyncResult | None = None,
) -> dict:
    session = load_session(session_dir)
    if session.capture_mode is not CaptureMode.POV_RECORDING:
        # 체력바 색의 뜻이 본인 시점과 다르고, 관전자 시야는 판단 근거로 쓸 수 없다
        return {
            "pipeline_version": VERSION,
            "session_id": session.session_id,
            "detector": detector.name,
            "hold_reason": "본인 시점 녹화만 분석할 수 있음 (리플레이는 아직 지원하지 않음)",
            "omitted_scenes": 0,
            "scenes": [],
        }
    sync = sync or synchronize(session_dir, artifact_id=session.session_id)
    chosen = select_death_scenes(session_dir, sync, champion=champion)
    health = read_health(session_dir)
    video = session_dir / Path(session.video.relative_path).name
    return {
        "pipeline_version": VERSION,
        "session_id": session.session_id,
        "detector": detector.name,
        "hold_reason": chosen.hold_reason,
        "omitted_scenes": chosen.omitted,
        "scenes": [
            analyze_selected(s, sync, detector, health, session.session_id, video)
            for s in chosen.scenes
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화에서 내 사망 장면을 분석한다")
    ap.add_argument("session", type=Path, help="세션 폴더 (rec_...)")
    ap.add_argument("--weights", type=Path, help="YOLO 가중치. 없으면 색 규칙 탐지기")
    ap.add_argument("--champion", help="내 챔피언을 자동으로 못 찾을 때")
    ap.add_argument("--output", type=Path, help="결과 JSON 을 저장할 새 파일")
    args = ap.parse_args(argv)
    if args.output and args.output.exists():
        ap.error("이미 있는 파일에는 저장하지 않습니다")
    detector = (
        YoloScreenBarDetector(args.weights) if args.weights else RuleScreenBarDetector()
    )
    result = run_session(args.session, detector, champion=args.champion)
    if args.output:
        args.output.write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    from chronos.agents.coach import CoachingCard

    for s in result["scenes"]:
        print(CoachingCard.model_validate(s["card"]).render())
    if result["hold_reason"]:
        print(result["hold_reason"], file=sys.stderr)
    return 0 if result["scenes"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

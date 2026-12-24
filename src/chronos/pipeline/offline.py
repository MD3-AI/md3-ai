"""합성 경기의 장면별 판단을 검증한 뒤 한 트랜잭션으로 저장한다."""

from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from sqlalchemy import select

from chronos.agents.coach import build_card
from chronos.agents.llm import LLMClient, client_from_env
from chronos.agents.narrator import narrate
from chronos.agents.priority import prioritize
from chronos.analysis import analyze_scene
from chronos.collectors.fixture import Fixture
from chronos.features import build_scene_features
from chronos.paths import FIXTURES, ROOT
from chronos.pipeline.run_log import record_run
from chronos.schemas import (
    MatchReport,
    SceneReport,
    VerificationStatus,
)
from chronos.storage.database import (
    data_id,
    evidence,
    features,
    matches,
    reports,
    runs,
    scene_key,
)
from chronos.vision import FixtureVisionExtractor, load_vision_calibration

VERSION = "0.2.0"


class AnalysisFailed(RuntimeError):
    def __init__(self, run_id: str):
        self.run_id = run_id
        super().__init__(run_id)


def analyze(scene, video, extractor):
    vision = extractor.extract(scene=scene, video=video, sync=None)
    values = build_scene_features(scene, vision)
    lookup = {ev.evidence_id: ev for ev in vision.evidence}
    result = analyze_scene(scene, values, lookup)
    report = SceneReport(
        match_id=scene.match_id,
        scene_id=scene.scene_id,
        decision_ms=scene.decision_ms,
        whose_action=scene.subject_participant_ids,
        where=scene.location.zone if scene.location else None,
        observed_action={
            "label": result.observed_action_label,
            "evidence_ids": result.observed_action_evidence_ids,
        },
        observed_outcome={
            "label": result.observed_outcome_label,
            "evidence_ids": result.observed_outcome_evidence_ids,
        },
        alternatives=result.alternatives,
        limitations=result.limitations,
        verification_status=VerificationStatus.PASSED,
        pipeline_version=VERSION,
        judgment_held=result.judgment_held,
        hold_reason=result.hold_reason,
    )
    card = build_card(report, values, lookup)
    return vision, values, report, card


def run_analysis(engine, mid, *, persist_log=True, llm: LLMClient | None = None):
    """llm 을 주지 않으면 환경 설정을 따른다 (기본은 모델 없이 고정 문장)."""
    started = perf_counter()
    rid = str(uuid4())
    state = {
        "status": "pending",
        "created_at": datetime.now(UTC).isoformat(),
        "pipeline_version": VERSION,
    }
    with engine.begin() as db:
        raw = db.scalar(select(matches.c.data).where(matches.c.match_id == mid))
        if raw is None:
            raise KeyError(mid)
        db.execute(runs.insert().values(run_id=rid, match_id=mid, data=state))

    def update(db, status):
        state["status"] = status
        db.execute(runs.update().where(runs.c.run_id == rid).values(data=state))

    try:
        state["stage"] = "load"
        with engine.begin() as db:
            update(db, "running")
        bundle = Fixture.model_validate(raw)
        extractor = FixtureVisionExtractor(
            FIXTURES / "fixture_001_vision_sample.json",
            load_vision_calibration(ROOT / "configs/vision/minimap_1080p_default.yaml"),
        )
        output = []
        cards = []
        explanations = []
        state["coach_runs"] = []
        warnings = []
        pending = []
        # 모델은 수십 초가 걸릴 수 있어 DB 를 잠그기 전에 끝낸다
        llm = llm or client_from_env()
        for scene in bundle.scenes:
            state["stage"] = "analyze"
            sid = scene_key(mid, scene)
            vision, values, report, card = analyze(
                scene, bundle.video_artifact, extractor
            )
            card, trace = prioritize(card)
            state["coach_runs"].append(trace)
            state["stage"] = "explain"
            explanations.append(narrate(card, llm).model_dump(mode="json"))
            cards.append(card.model_dump(mode="json"))
            warnings.extend(vision.warnings)
            output.append(report)
            pending.append((sid, vision, values))
        state["stage"] = "store"
        with engine.begin() as db:
            for sid, vision, values in pending:
                db.execute(
                    features.insert().values(
                        run_id=rid, scene_id=sid, data=values.to_dict()
                    )
                )
                for ev in vision.evidence:
                    eid = data_id(
                        "evidence",
                        sid,
                        ev.type.value,
                        vision.artifact_id,
                        ev.observed_at_ms,
                        ev.evidence_id,
                    )
                    db.execute(
                        evidence.insert().values(
                            run_id=rid, scene_id=sid, evidence_id=eid, data=ev.to_dict()
                        )
                    )
            if not output:
                raise ValueError("분석 장면 없음")
            report = MatchReport(
                report_id=data_id("report", rid),
                match_id=bundle.match.match_id,
                pipeline_version=VERSION,
                cache_key=data_id("cache", mid, VERSION),
                scenes=output,
                warnings=warnings,
                is_synthetic_validation=True,
            )
            db.execute(reports.insert().values(run_id=rid, data=report.to_dict()))
            state["coaching"] = cards
            state["explanations"] = explanations
            state["stage"] = "done"
            update(db, "partial" if warnings else "completed")
    except Exception as exc:
        with engine.begin() as db:
            state["error"] = type(exc).__name__
            update(db, "failed")
        raise AnalysisFailed(rid) from exc
    finally:
        if persist_log:
            record_run(rid, state, started)
    return rid

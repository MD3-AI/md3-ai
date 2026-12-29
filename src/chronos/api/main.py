"""합성 경기 분석용 로컬 API."""

from contextlib import asynccontextmanager
from threading import Lock
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from chronos.api.ai_coach import router as ai_router
from chronos.api.clip_coach import router as clip_router
from chronos.api.feedback import router as feedback_router
from chronos.api.grading import router as grading_router
from chronos.api.history import router
from chronos.api.match_review import router as fights_router
from chronos.api.principles import router as principles_router
from chronos.api.replay_view import router as replay_router
from chronos.api.studio import router as studio_router
from chronos.api.video import HEADERS, local_only
from chronos.api.video import router as video_router
from chronos.collectors.fixture import load_fixture
from chronos.feedback.provenance import describe_run
from chronos.feedback.service import load_scene
from chronos.paths import ROOT, artifact_root
from chronos.pipeline.offline import AnalysisFailed, run_analysis
from chronos.schemas import SceneReport, validate_scene_report_evidence
from chronos.storage.database import (
    database_url,
    matches,
    open_db,
    reports,
    runs,
    save_match,
)


class ImportMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    match_id: Literal["fixture_001"]


def create_app(url=None):
    @asynccontextmanager
    async def lifespan(app):
        engine = open_db(url or database_url())
        app.state.engine = engine
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Chronos Coach", lifespan=lifespan)

    active_matches: set[str] = set()
    active_lock = Lock()
    app.state.local_playback = True
    app.include_router(router)
    app.include_router(video_router)
    app.include_router(clip_router)
    app.include_router(studio_router)
    app.include_router(fights_router)
    app.include_router(principles_router)
    app.include_router(ai_router)
    app.include_router(replay_router)
    app.include_router(grading_router)
    app.include_router(feedback_router)

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ROOT / "frontend/index.html")

    @app.get("/app", include_in_schema=False)
    def user_app():
        """사용자 화면 틀. 기존 화면(/)은 그대로 둔다."""
        return FileResponse(ROOT / "frontend/app.html")

    @app.get("/app/font.woff2", include_in_schema=False)
    def user_app_font():
        return FileResponse(
            ROOT / "frontend/fonts/PretendardVariable.woff2", media_type="font/woff2"
        )

    @app.api_route(
        "/app/home-video",
        methods=["GET", "HEAD"],
        include_in_schema=False,
        dependencies=[Depends(local_only)],
    )
    def home_video():
        """첫 화면 배경. 다른 플레이어가 보이는 영상이라 이 PC에서만 연다."""
        path = artifact_root() / "ui" / "home.mp4"
        if not path.is_file():
            raise HTTPException(404, "배경 영상이 없습니다.")
        return FileResponse(path, media_type="video/mp4", headers=HEADERS)

    @app.get("/health")
    def health():
        with app.state.engine.connect() as db:
            db.execute(select(1))
        return {"status": "ok"}

    @app.post("/matches")
    def register(body: ImportMatch):
        bundle = load_fixture()
        if body.match_id != bundle.match.match_id:
            raise HTTPException(404, "합성 경기 없음")
        try:
            return {"match_id": save_match(app.state.engine, bundle)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/matches")
    def list_matches():
        with app.state.engine.connect() as db:
            return [
                {"match_id": key, "source_id": data["match"]["match_id"]}
                for key, data in db.execute(select(matches))
            ]

    @app.get("/matches/{match_id}")
    def detail(match_id: str):
        with app.state.engine.connect() as db:
            raw = db.scalar(
                select(matches.c.data).where(matches.c.match_id == match_id)
            )
            if raw is None:
                raise HTTPException(404, "경기 없음")
            ids = db.scalars(
                select(runs.c.run_id).where(runs.c.match_id == match_id)
            ).all()
            return {"match_id": match_id, "original": raw, "run_ids": ids}

    @app.post("/matches/{match_id}/analyses")
    def analyze(match_id: str):
        with active_lock:
            if match_id in active_matches:
                raise HTTPException(
                    409, "이 경기는 이미 분석 중입니다. 완료 후 다시 시도하세요."
                )
            active_matches.add(match_id)
        try:
            return {"run_id": run_analysis(app.state.engine, match_id)}
        except AnalysisFailed as exc:
            raise HTTPException(
                500, {"run_id": exc.run_id, "status": "failed"}
            ) from exc
        except KeyError as exc:
            raise HTTPException(404, "경기 없음") from exc
        finally:
            with active_lock:
                active_matches.discard(match_id)

    @app.get("/analyses/{run_id}")
    def result(run_id: str):
        with app.state.engine.connect() as db:
            row = db.execute(select(runs).where(runs.c.run_id == run_id)).first()
            if not row:
                raise HTTPException(404, "분석 이력 없음")
            report = db.scalar(select(reports.c.data).where(reports.c.run_id == run_id))
            return {
                "run_id": run_id,
                "match_id": row.match_id,
                **row.data,
                "report": report,
                "provenance": [p.model_dump() for p in describe_run(row.data, report)],
            }

    @app.get("/analyses/{run_id}/scenes/{scene_id}/evidence")
    def decision_evidence(run_id: str, scene_id: str):
        """판단 카드가 인용한 검증된 근거의 시각과 인원만 공개한다."""
        try:
            with app.state.engine.connect() as db:
                _, raw, lookup = load_scene(db, run_id, scene_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, "저장된 근거를 읽을 수 없습니다.") from exc
        scene = SceneReport.model_validate(raw)
        if validate_scene_report_evidence(scene, lookup):
            raise HTTPException(409, "근거 검증에 실패했습니다.")
        ids = sorted({key for alt in scene.alternatives for key in alt.evidence_ids})
        items = []
        for key in ids if not scene.judgment_held else []:
            ev = lookup[key]
            counts = {
                k: ev.payload[k]
                for k in ("nearby_ally_count", "nearby_enemy_count_observed")
                if type(ev.payload.get(k)) is int
            }
            items.append(
                {
                    "id": key,
                    "observed_ms": ev.observed_at_ms,
                    "available_ms": ev.available_at_ms,
                    "source": ev.type.value,
                    "quality": ev.quality.value,
                    "counts": counts,
                }
            )
        return {"scene_id": scene_id, "decision_ms": scene.decision_ms, "items": items}

    return app


app = create_app()

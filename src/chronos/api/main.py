"""합성 경기 분석용 로컬 API."""

from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from chronos.api.history import router
from chronos.api.video import router as video_router
from chronos.collectors.fixture import load_fixture
from chronos.paths import ROOT
from chronos.pipeline.offline import AnalysisFailed, run_analysis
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

    app.state.local_playback = True
    app.include_router(router)
    app.include_router(video_router)

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(ROOT / "frontend/index.html")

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
        try:
            return {"run_id": run_analysis(app.state.engine, match_id)}
        except AnalysisFailed as exc:
            raise HTTPException(
                500, {"run_id": exc.run_id, "status": "failed"}
            ) from exc
        except KeyError as exc:
            raise HTTPException(404, "경기 없음") from exc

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
            }

    return app


app = create_app()

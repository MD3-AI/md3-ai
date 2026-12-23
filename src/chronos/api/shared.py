"""팀 공용 전적 API. 로컬 파일 및 게임 실행 경로는 등록하지 않는다."""

from fastapi import FastAPI

from chronos.api.history import router

app = FastAPI(title="Chronos History", docs_url=None, redoc_url=None)
app.include_router(router)

"""녹화 관제 웹 서버 (FastAPI). 개발 전용, 기본은 이 PC(127.0.0.1)에서만 열린다.

보안:
- 시작할 때 만든 무작위 토큰이 있어야 화면(`/?t=토큰`)과 API(`X-Chronos-Token` 머리글)를 쓸 수 있다.
  → 다른 웹사이트가 몰래 녹화 시작·세션 삭제를 요청할 수 없다 (브라우저는 남의 사이트 요청에
    이 머리글을 붙이지 못한다).
- 세션 ID 는 `rec_...` 모양만 받는다 (폴더 밖 경로 차단).
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from chronos.recording.service import RecorderService, SessionNotFound

STATIC = Path(__file__).parent / "static"


class ReplayStart(BaseModel):
    game_id: int = Field(ge=0)
    follow: str = Field(default="me", max_length=40)
    start_s: float = Field(default=0.0, ge=0)
    minutes: float | None = Field(default=None, gt=0, le=120)


class WindowStart(BaseModel):
    hwnd: int = Field(gt=0)
    minutes: float | None = Field(default=None, gt=0, le=240)


class HighlightStart(BaseModel):
    champion: str = Field(min_length=1, max_length=40)
    top: int = Field(default=6, ge=1, le=20)


class HighlightOpen(BaseModel):
    play: bool = True


class FogAnswer(BaseModel):
    confirmed: bool


def create_app(
    service: RecorderService,
    token: str | None = None,
    on_exit: Callable[[], None] | None = None,
) -> FastAPI:
    token = token or secrets.token_urlsafe(18)
    app = FastAPI(
        title="Chronos 녹화 관제", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.token = token
    app.state.service = service

    def need_token(x_chronos_token: str = Header(default="")) -> None:
        if not secrets.compare_digest(x_chronos_token, token):
            raise HTTPException(status_code=403, detail="invalid token")

    @app.exception_handler(SessionNotFound)
    async def _not_found(_: Request, e: SessionNotFound) -> JSONResponse:
        return JSONResponse({"detail": f"session not found: {e}"}, status_code=404)

    @app.exception_handler(RuntimeError)
    async def _conflict(_: Request, e: RuntimeError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=409)

    @app.exception_handler(ValueError)
    async def _bad(_: Request, e: ValueError) -> JSONResponse:
        return JSONResponse({"detail": str(e)}, status_code=400)

    @app.get("/", response_class=HTMLResponse)
    def index(t: str = Query(default="")) -> HTMLResponse:
        if not secrets.compare_digest(t, token):
            return HTMLResponse(
                "<h3>토큰이 필요합니다. 녹화 관제를 실행한 터미널에 나온 주소로 여세요.</h3>",
                status_code=403,
            )
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(
            html.replace("__CHRONOS_TOKEN__", token),
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    api = [Depends(need_token)]

    @app.get("/api/status", dependencies=api)
    def status() -> dict[str, Any]:
        return service.status()

    @app.get("/api/live", dependencies=api)
    def live() -> dict[str, Any]:
        return service.live_feed()

    @app.post("/api/record/start", dependencies=api)
    def start() -> dict[str, Any]:
        return {"session_id": service.start_recording()}

    @app.post("/api/record/stop", dependencies=api)
    def stop() -> dict[str, Any]:
        return service.stop_recording()

    @app.post("/api/demo/restart", dependencies=api)
    def demo_restart() -> dict[str, Any]:
        service.restart_demo_game()
        return {"ok": True}

    @app.get("/api/settings", dependencies=api)
    def get_settings() -> dict[str, Any]:
        return service.get_settings()

    @app.put("/api/settings", dependencies=api)
    def put_settings(changes: dict[str, Any]) -> dict[str, Any]:
        return service.update_settings(changes)

    @app.get("/api/preflight", dependencies=api)
    def get_preflight() -> dict[str, Any]:
        return service.preflight_result()

    @app.post("/api/preflight", dependencies=api)
    def run_preflight() -> dict[str, Any]:
        service.run_preflight()
        return service.preflight_result()

    @app.get("/api/logs", dependencies=api)
    def logs(after: int = 0) -> list[dict[str, Any]]:
        return service.logs(after)

    @app.get("/api/sessions", dependencies=api)
    def sessions() -> list[dict[str, Any]]:
        return service.sessions()

    @app.get("/api/sessions/{sid}", dependencies=api)
    def detail(sid: str) -> dict[str, Any]:
        return service.detail(sid)

    @app.get("/api/sessions/{sid}/insights", dependencies=api)
    def insights(sid: str) -> dict[str, Any]:
        return service.insights(sid)

    @app.post("/api/sessions/{sid}/open", dependencies=api)
    def open_folder(sid: str) -> dict[str, Any]:
        return {"result": service.open_folder(sid)}

    @app.post("/api/folder/open", dependencies=api)
    def open_root() -> dict[str, Any]:
        return {"result": service.open_folder()}

    @app.post("/api/app/shutdown", dependencies=api)
    def app_shutdown() -> dict[str, Any]:
        """관제 종료 버튼. 응답을 보낸 뒤 서버를 끈다 (녹화 중이면 먼저 저장)."""
        if on_exit is None:
            raise RuntimeError("이 실행 방식에서는 화면에서 끌 수 없습니다")
        result = service.prepare_exit()
        threading.Timer(0.5, on_exit).start()
        return result

    @app.get("/api/replay/games", dependencies=api)
    def replay_games(n: int = 10) -> list[dict[str, Any]]:
        return service.replay_games(n)

    @app.get("/api/replay/games/{game_id}/people", dependencies=api)
    def replay_people(game_id: int) -> list[dict[str, Any]]:
        return service.replay_people(game_id)

    @app.get("/api/replay/status", dependencies=api)
    def replay_status() -> dict[str, Any]:
        return service.replay_status()

    @app.post("/api/replay/start", dependencies=api)
    def replay_start(body: ReplayStart) -> dict[str, Any]:
        return service.start_replay(
            body.game_id, body.follow, body.start_s, body.minutes
        )

    @app.get("/api/window/list", dependencies=api)
    def window_list() -> list[dict[str, Any]]:
        return service.window_list()

    @app.post("/api/window/start", dependencies=api)
    def window_start(body: WindowStart) -> dict[str, Any]:
        return service.start_window(body.hwnd, body.minutes)

    @app.post("/api/window/stop", dependencies=api)
    def window_stop() -> dict[str, Any]:
        return service.stop_window()

    @app.post("/api/window/folder", dependencies=api)
    def window_folder() -> dict[str, Any]:
        return {"result": service.open_window_folder()}

    @app.get("/api/highlights/status", dependencies=api)
    def highlight_status() -> dict[str, Any]:
        return service.highlight_status()

    @app.get("/api/sessions/{sid}/highlights", dependencies=api)
    def highlight_options(sid: str) -> dict[str, Any]:
        return service.highlight_options(sid)

    @app.post("/api/sessions/{sid}/highlights", dependencies=api)
    def highlight_start(sid: str, body: HighlightStart) -> dict[str, Any]:
        return service.start_highlights(sid, body.champion, body.top)

    @app.post("/api/sessions/{sid}/highlights/open", dependencies=api)
    def highlight_open(sid: str, body: HighlightOpen) -> dict[str, Any]:
        return {"result": service.open_highlights(sid, play=body.play)}

    @app.post("/api/sessions/{sid}/fog", dependencies=api)
    def fog(sid: str, body: FogAnswer) -> dict[str, Any]:
        return service.confirm_fog(sid, body.confirmed)

    @app.delete("/api/sessions/{sid}", dependencies=api)
    def delete(sid: str) -> dict[str, Any]:
        service.delete(sid)
        return {"deleted": sid}

    return app

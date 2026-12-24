"""사용자 PC에서 실행하는 전적 검색 및 리플레이 창."""

import json
import re
import socket
import sys
import webbrowser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from chronos.api.clip_coach import router as clip_router
from chronos.api.video import local_only, playback_kind, router


class Search(BaseModel):
    riot_id: str = Field(min_length=3, max_length=64)
    start: int = Field(default=0, ge=0, le=95, multiple_of=5)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def query(url, body=None):
    data = json.dumps(body.model_dump()).encode() if body else None
    request = Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=60) as response:
            result = json.loads(response.read(2_000_000))
            if not isinstance(result, dict):
                raise HTTPException(502, "잘못된 전적 서버 응답입니다.")
            return result
    except HTTPError as exc:
        if exc.code in (404, 422, 429):
            raise HTTPException(
                exc.code, "Riot ID 또는 조회 제한을 확인하세요."
            ) from exc
        raise HTTPException(502, "전적 서버 응답 오류입니다.") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(502, "전적 서버 주소와 연결을 확인하세요.") from exc


def desktop(server):
    server = server.strip().rstrip("/")
    url = urlsplit(server)
    if server and (
        not url.hostname
        or url.username is not None
        or url.path
        or url.query
        or url.fragment
        or not (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1"))
        )
    ):
        raise ValueError("팀의 HTTPS 서버 주소를 입력하세요.")
    app = FastAPI(dependencies=[Depends(local_only)], openapi_url=None)
    app.include_router(router)
    app.include_router(clip_router)

    @app.get("/")
    def home():
        return FileResponse(
            Path(__file__).resolve().parent / "frontend/index.html",
            headers={"Content-Security-Policy": "frame-ancestors 'none'"},
        )

    @app.get("/history/config")
    def config():
        if not server:
            return {"desktop": True, "video_only": True, "enabled": False}
        return {**query(server + "/history/config"), "desktop": True}

    if not server:
        return app

    @app.post("/history")
    def history(body: Search):
        result = query(server + "/history", body)
        for item in result["matches"][:5]:
            item["playback"] = playback_kind(item["id"], item.get("game_version", ""))
        return result

    @app.post("/history/{mid}/review")
    def review(mid: str, body: Search):
        if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
            raise HTTPException(404)
        return query(server + "/history/" + mid + "/review", body)

    return app


def main():
    settings = Path(
        sys.executable if getattr(sys, "frozen", False) else __file__
    ).with_name("chronos-server.txt")
    server = (
        sys.argv[1]
        if len(sys.argv) > 1
        else settings.read_text(encoding="utf-8-sig").strip()
        if settings.exists()
        else ""
    )
    checking = server in {"--check", "--check-model"}
    app = desktop("" if checking else server)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        address = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        service = uvicorn.Server(
            uvicorn.Config(app, proxy_headers=False, access_log=False)
        )
        if checking:
            from threading import Thread
            from urllib.request import urlopen

            thread = Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                with urlopen(address, timeout=8) as response:
                    if b"open-replay" not in response.read():
                        raise RuntimeError("Missing frontend")
                if server == "--check-model":
                    payload = {
                        "kind": "drop",
                        "answer": "engage",
                        "context": "risk",
                        "start": 10,
                    }
                    req = Request(
                        address + "coach/clip",
                        data=json.dumps(payload).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    with urlopen(req, timeout=235) as response:
                        result = json.load(response)
                        if result["mode"] != "local_order" and not result.get(
                            "compare"
                        ):
                            raise RuntimeError(
                                "Ollama qwen3:8b unavailable or selection rejected"
                            )
                        print(json.dumps(result["trace"]))
                print("Chronos Coach OK")
            finally:
                service.should_exit = True
                thread.join(timeout=5)
            return
        print("이 창을 닫으면 영상 복기와 로컬 코치 연결이 종료됩니다.", address)
        webbrowser.open(address)
        service.run(sockets=[sock])


if __name__ == "__main__":
    main()

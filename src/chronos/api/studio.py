"""사용자 화면(/app)에서 영상을 가져오는 세 가지 길: 리플레이 녹화, 저장된 녹화, 직접 한 판.

녹화는 Windows 의 녹화 관제가 한다. 이 모듈은 관제에 일을 시키고 결과 파일을 보여 줄 뿐이다.
관제 주소와 토큰은 관제가 이 PC 사용자 폴더에 적어 둔 파일에서 읽고, 브라우저에는 주지 않는다.
"""

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from chronos.api.clip_coach import Moment, measure, video_images
from chronos.api.history import champion_names
from chronos.api.video import HEADERS, local_only
from chronos.paths import ROOT, artifact_root
from chronos.preprocessing.scene_selection import find_champion, read_events
from chronos.recording import feedback_video
from chronos.recording.death_scenes import review_deaths
from chronos.recording.highlights import OUT_DIR
from chronos.recording.timeline import SessionTimeline

log = logging.getLogger(__name__)
SESSION = re.compile(r"rec_[A-Za-z0-9_]{1,60}")
CLIP = re.compile(r"(highlights|clip_[0-9]{2})\.mp4")
LINK_FILE = "match.json"  # 녹화가 어느 경기인지. session.json 형식은 건드리지 않는다
RIFT = 11
POLL_S = 2.0
WORKING = {"record", "highlight", "feedback"}
WATCH_S = 5.0  # 화면을 닫아 둬도 게임이 끝난 것을 알아채는 주기
MATCH_WAIT_S = 120.0  # 게임이 끝나고 대전 기록에 뜰 때까지
KEEP_WAITING_S = 60.0  # 관제가 잠깐 답하지 않아도 이만큼은 기다린다
OFF = "녹화 프로그램이 꺼져 있습니다."


def only_app(x_chronos_studio: str = Header(default="")) -> None:
    """다른 웹사이트는 이 머리글을 붙이지 못한다. 녹화를 몰래 시작할 수 없게 한다."""
    if x_chronos_studio != "1":
        raise HTTPException(403, "앱 화면에서만 쓸 수 있습니다.")


router = APIRouter(prefix="/studio", dependencies=[Depends(local_only)])
ACT = [Depends(only_app)]


# ------------------------------------------------------------------ 관제와 말하기
def panel_file() -> Path:
    base = os.getenv("LOCALAPPDATA")
    home = Path(base) if base else Path.home() / ".local" / "share"
    return home / "ChronosCoach" / "panel_url.txt"


def panel(method: str, path: str, body: dict | None = None):
    try:
        url = urlsplit(panel_file().read_text(encoding="utf-8").strip())
        token = parse_qs(url.query)["t"][0]
    except (OSError, KeyError, ValueError) as exc:
        raise HTTPException(503, OFF) from exc
    if url.hostname not in {"127.0.0.1", "localhost"}:
        raise HTTPException(503, OFF)
    try:
        r = httpx2.request(
            method,
            f"http://{url.netloc}/api{path}",
            json=body,
            headers={"X-Chronos-Token": token},
            timeout=20,
        )
        data = r.json()
    except (httpx2.HTTPError, ValueError) as exc:
        raise HTTPException(503, OFF) from exc
    if r.status_code >= 400:
        detail = data.get("detail") if isinstance(data, dict) else None
        raise HTTPException(
            409, detail if isinstance(detail, str) else "녹화 프로그램 오류"
        )
    return data


# ------------------------------------------------------------------ 녹화 파일
def session_dir(sid: str) -> Path:
    base = (artifact_root() / "recordings").resolve()
    folder = base / sid
    if (
        not SESSION.fullmatch(sid)
        or folder.resolve() != folder
        or not (folder / "session.json").is_file()
    ):
        raise HTTPException(404, "녹화를 찾을 수 없습니다.")
    return folder


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=1)
def latest_names() -> dict[str, str]:
    r = httpx2.get("https://ddragon.leagueoflegends.com/api/versions.json", timeout=5)
    r.raise_for_status()
    return champion_names(".".join(r.json()[0].split(".")[:2]))


def korean(alias: str | None) -> str | None:
    try:
        return latest_names().get((alias or "").lower(), alias)
    except (httpx2.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return alias


def made_highlights(sid: str) -> dict | None:
    folder = artifact_root() / OUT_DIR / sid
    if not (folder / "highlights.mp4").is_file():
        return None
    data = read_json(folder / "highlights.json")
    return {
        "champion": data.get("champion"),
        "clips": [
            {"file": c["file"], "title": c["title"]} for c in data.get("clips", [])
        ],
    }


def made_feedback(sid: str) -> dict | None:
    """하이라이트와 따로 만드는 피드백 영상."""
    folder = artifact_root() / OUT_DIR / sid
    if not (folder / feedback_video.FILE).is_file():
        return None
    return {"scenes": read_json(folder / feedback_video.INFO).get("scenes")}


def summary(folder: Path) -> dict | None:
    data = read_json(folder / "session.json")
    video, replay = data.get("video") or {}, data.get("replay") or {}
    if data.get("status") not in {"completed", "aborted"} or not video.get(
        "duration_ms"
    ):
        return None
    link = read_json(folder / LINK_FILE)
    game = data.get("game") or {}
    match_id = game.get("match_id") or link.get("match_id")
    if not match_id and replay.get("game_id"):
        match_id = f"KR_{replay['game_id']}"
    return {
        "id": folder.name,
        "started_at": data.get("started_at_utc"),
        "duration_s": video["duration_ms"] / 1000,
        "kind": "replay" if replay else "play",
        "capture_mode": data.get("capture_mode"),
        "champion": link.get("champion") or korean(replay.get("followed_champion")),
        "match_id": match_id,
        "game_id": replay.get("game_id"),
        "complete": data["status"] == "completed",
        "highlights": made_highlights(folder.name),
        "feedback": made_feedback(folder.name),
    }


def match_of(started_at: str, games: list[dict]) -> dict | None:
    """녹화 시작 시각이 들어가는 경기. 둘 이상이면 고르지 않는다."""
    at = datetime.fromisoformat(started_at).timestamp() * 1000
    found = [
        g
        for g in games
        if g["created_ms"] - 60_000 <= at <= g["created_ms"] + g["duration_s"] * 1000
    ]
    return found[0] if len(found) == 1 else None


def link(sid: str) -> dict:
    """직접 한 판을 찍은 녹화를 롤 클라이언트의 최근 경기와 잇는다."""
    folder = session_dir(sid)
    known = summary(folder) or {}
    if known.get("match_id") and known.get("champion"):
        return known
    data = read_json(folder / "session.json")
    if data.get("replay"):
        return known
    game = match_of(data["started_at_utc"], panel("GET", "/replay/games?n=20"))
    if game:
        row = {
            "match_id": f"KR_{game['game_id']}",
            "champion": game.get("champion_name"),
            "map_id": game.get("map_id"),
        }
        (folder / LINK_FILE).write_text(
            json.dumps(row, ensure_ascii=False), encoding="utf-8"
        )
    return summary(folder) or {}


# ------------------------------------------------------------------ 이어서 하는 일
class Studio:
    """녹화가 끝나면 경기를 찾아 잇고 하이라이트까지 만든다. 브라우저를 닫아도 이어진다."""

    def __init__(self):
        self.lock = threading.Lock()
        self.noticing = threading.Lock()  # 화면과 watch 가 같은 게임을 두 번 잡지 않게
        self.closed = threading.Event()
        self.job: dict | None = None
        self.live: str | None = None  # 지금 찍고 있는 본인 게임
        self.waiting: list[str] = []  # 끝났지만 아직 처리하지 못한 본인 게임

    @property
    def busy(self) -> bool:
        return bool(self.job) and self.job["phase"] in WORKING

    def _set(self, **changes) -> None:
        with self.lock:
            self.job = {**(self.job or {}), **changes}

    def begin(self, work, **job) -> bool:
        with self.lock:
            if self.busy:
                return False
            self.job = {"session_id": None, "step": "", "error": None, **job}
            self.job["started_at"] = time.time()
        threading.Thread(target=self._run, args=(work,), daemon=True).start()
        return True

    def _run(self, work) -> None:
        try:
            work()
        except HTTPException as exc:
            self._set(phase="failed", error=exc.detail)
        except Exception as exc:  # noqa: BLE001 - 화면에 실패를 알리고 앱은 계속 켜 둔다
            self._set(
                phase="failed", error=f"처리하지 못했습니다 ({type(exc).__name__})."
            )

    def _ask(self, path: str) -> dict:
        """오래 걸리는 녹화 중 관제가 한 번 늦게 답했다고 포기하지 않는다."""
        until = time.monotonic() + KEEP_WAITING_S
        while True:
            try:
                return panel("GET", path)
            except HTTPException as exc:
                if exc.status_code != 503 or time.monotonic() > until:
                    raise
                time.sleep(POLL_S)

    def follow_replay(self) -> None:
        while True:
            job = self._ask("/replay/status").get("job") or {}
            if job.get("state") != "running":
                break
            self._set(step=job.get("step") or "준비 중")
            time.sleep(POLL_S)
        if job.get("state") != "done" or not job.get("session_id"):
            raise HTTPException(
                409, job.get("error") or "리플레이를 녹화하지 못했습니다."
            )
        if job.get("status") != "completed":
            raise HTTPException(
                409, "녹화가 중간에 끊겼습니다. 롤 창을 닫지 말고 다시 해 주세요."
            )
        self._set(session_id=job["session_id"])
        self.both(job["session_id"])

    def both(self, sid: str) -> None:
        """하이라이트와 피드백 영상을 차례로 만든다. 하나가 안 돼도 다른 하나는 만든다."""
        made, film, failed = False, False, None
        try:
            made = self.highlight(sid)
        except HTTPException as exc:
            failed = exc
        try:
            film = self.feedback(sid)
        except Exception:
            log.exception("피드백 영상을 만들지 못함")
        if failed:
            raise failed
        self.finish(highlights=made, feedback=film)

    def finish(self, **made: bool) -> None:
        self._set(phase="done", step="", **made)

    def feedback(self, sid: str) -> bool:
        self._set(phase="feedback", session_id=sid, step="죽은 장면을 고르는 중")
        folder, path, last = session_dir(sid), video_path(sid), 0.0
        mode = read_json(folder / "session.json").get("capture_mode")

        def wait() -> None:
            """만드는 중에 다음 판이 시작되면 끝날 때까지 멈춘다."""
            nonlocal last
            if time.monotonic() - last < 3:
                return
            while True:
                try:
                    playing = panel("GET", "/status").get("recording")
                except HTTPException:
                    playing = False  # 녹화 프로그램이 꺼져 있다
                last = time.monotonic()
                if not playing:
                    return
                time.sleep(POLL_S)

        def look(at_ms: int) -> list[dict]:
            if mode != "pov_recording":
                return []  # 리플레이 화면은 내가 그때 본 화면이 아니다
            try:
                moment = Moment(decision_ms=at_ms, view="live")
                return measure(moment, video_images(path, at_ms))["units"]
            except HTTPException:
                return []  # 모델이 없어도 영상은 만든다

        wait()
        made = feedback_video.build(
            folder,
            deaths(sid),
            artifact_root(),
            look=look,
            wait=wait,
            on_step=lambda text: self._set(step=text),
        )
        return made is not None

    def highlight(self, sid: str, champion: str | None = None) -> bool:
        self._set(phase="highlight", session_id=sid, step="경기를 확인하는 중")
        if champion is None:
            champion = link(sid).get("champion")
        options = panel("GET", f"/sessions/{sid}/highlights")
        if champion not in options["champions"]:
            champion = options["guess"]
        if champion is None:
            # 킬 기록이 없거나 누구인지 모른다. 녹화와 분석은 그대로 쓸 수 있다
            return False
        self._start_highlights(sid, champion)
        while True:
            job = self._ask("/highlights/status").get("job") or {}
            if job.get("state") != "running":
                break
            self._set(step=job.get("step") or "")
            time.sleep(POLL_S)
        if job.get("state") == "failed":
            raise HTTPException(
                409, "하이라이트를 만들지 못했습니다. 녹화는 저장돼 있습니다."
            )
        return job.get("state") == "done"

    def _start_highlights(self, sid: str, champion: str) -> None:
        """다음 판을 찍는 동안에는 관제가 거절하므로 그 판이 끝나기를 기다린다."""
        while True:
            if self._ask("/status").get("recording"):
                self._set(step="지금 하는 게임이 끝나기를 기다리는 중")
                time.sleep(POLL_S)
                continue
            try:
                panel(
                    "POST",
                    f"/sessions/{sid}/highlights",
                    {"champion": champion, "top": 6},
                )
                return
            except HTTPException:
                # 확인한 직후에 게임이 시작됐을 때만 다시 기다린다
                if not self._ask("/status").get("recording"):
                    raise

    def finish_play(self, sid: str) -> None:
        """방금 끝난 본인 게임: 대전 기록에 뜨기를 기다렸다가 하이라이트를 만든다."""
        until = time.monotonic() + MATCH_WAIT_S
        self._set(step="대전 기록에서 이 경기를 찾는 중")
        while not link(sid).get("match_id") and time.monotonic() < until:
            time.sleep(POLL_S * 5)
        self.both(sid)

    def notice(self, status: dict, replay: dict) -> None:
        """관제가 이미 하고 있는 녹화를 이어받는다."""
        with self.noticing:
            self._notice(status, replay)

    def watch(self) -> None:
        """앱이 켜져 있는 동안 계속 돈다. 브라우저를 열어 두지 않아도 된다."""
        while not self.closed.is_set():
            try:
                self.notice(panel("GET", "/status"), panel("GET", "/replay/status"))
            except HTTPException:
                pass  # 관제가 꺼져 있다. 켜지면 다시 이어진다
            except Exception:
                log.exception("녹화 상태를 확인하지 못함")
            self.closed.wait(WATCH_S)

    def _notice(self, status: dict, replay: dict) -> None:
        if replay.get("running") and not self.busy:
            game_id = (replay.get("job") or {}).get("game_id")
            self.begin(
                self.follow_replay, phase="record", kind="replay", game_id=game_id
            )
            return
        now = status.get("session_id") if status.get("recording") else None
        # 연달아 게임해도 앞 판을 잊지 않도록 끝난 판은 줄을 세운다
        if self.live and self.live != now:
            self.waiting.append(self.live)
        self.live = now
        if self.waiting and not now:
            sid = self.waiting[0]
            # 다른 영상을 만드는 중이면 끝난 뒤에 다시 시도한다
            if self.begin(
                lambda: self.finish_play(sid),
                phase="highlight",
                kind="play",
                session_id=sid,
            ):
                self.waiting.pop(0)


def studio_of(app: FastAPI) -> Studio:
    if not hasattr(app.state, "studio"):
        app.state.studio = Studio()
    return app.state.studio


def studio(request: Request) -> Studio:
    return studio_of(request.app)


def start_watch(app: FastAPI) -> None:
    threading.Thread(target=studio_of(app).watch, daemon=True).start()


# ------------------------------------------------------------------ 주소
class Replay(BaseModel):
    game_id: int = Field(gt=0)
    # 검색으로 찾은 경기에서 따라갈 챔피언(영문). 없으면 롤에 로그인한 본인
    champion: str | None = Field(default=None, pattern=r"^[A-Za-z]{2,30}$")


class Highlight(BaseModel):
    champion: str | None = Field(default=None, min_length=1, max_length=40)


@router.get("/status")
def status(request: Request):
    s = studio(request)
    can_quit = hasattr(request.app.state, "on_exit")
    try:
        now, replay = panel("GET", "/status"), panel("GET", "/replay/status")
    except HTTPException as exc:
        return {
            "ready": False,
            "message": exc.detail,
            "can_start": sys.platform == "win32",
            "can_quit": can_quit,
            "job": s.job,
        }
    s.notice(now, replay)
    live = now.get("live") or {}
    return {
        "ready": True,
        "can_start": True,
        "can_quit": can_quit,
        "auto": bool(now.get("auto")),
        "recording": bool(now.get("recording")),
        "elapsed_s": (live.get("elapsed_ms") or 0) / 1000,
        "job": s.job,
    }


@router.post("/recorder", dependencies=ACT, status_code=202)
def start_recorder():
    """꺼진 녹화 프로그램을 켠다. 이미 켜져 있으면 실행기가 새로 켜지 않는다."""
    if sys.platform != "win32":
        raise HTTPException(409, "녹화는 Windows 에서 앱을 켰을 때만 됩니다.")
    script = ROOT / "scripts" / "windows" / "start_recorder.ps1"
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass"]
        + ["-File", str(script), "--no-browser"],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return {"status": "starting"}


@router.get("/games")
def games():
    """롤 클라이언트에 로그인한 사람의 최근 경기."""
    recorded: dict[int, str] = {}
    for row in recordings()["items"]:
        if row["game_id"] and row["complete"]:
            recorded.setdefault(row["game_id"], row["id"])
    return [
        {**g, "recording": recorded.get(g["game_id"]), "rift": g["map_id"] == RIFT}
        for g in panel("GET", "/replay/games?n=20")
    ]


@router.post("/replay", dependencies=ACT, status_code=202)
def record_replay(body: Replay, request: Request):
    s = studio(request)
    if s.busy:
        raise HTTPException(409, "이미 다른 영상을 만들고 있습니다.")
    panel(
        "POST",
        "/replay/start",
        {"game_id": body.game_id, "follow": body.champion or "me"},
    )
    s.begin(s.follow_replay, phase="record", kind="replay", game_id=body.game_id)
    return s.job


@router.get("/recordings")
def recordings():
    base = artifact_root() / "recordings"
    rows = [summary(d) for d in base.glob("rec_*")] if base.is_dir() else []
    items = sorted((r for r in rows if r), key=lambda r: r["started_at"], reverse=True)
    return {"items": items}


def known(sid: str) -> dict:
    folder = session_dir(sid)
    try:
        row = link(sid)
    except HTTPException:  # 관제가 꺼져 있으면 아는 것만 보여 준다
        row = summary(folder)
    if not row:
        raise HTTPException(404, "끝나지 않은 녹화입니다.")
    return row


@router.get("/recordings/{sid}/deaths")
def deaths(sid: str):
    """본인이 죽은 장면과 되풀이된 점. 녹화할 때 남긴 게임 기록만 읽는다."""
    row, folder = known(sid), session_dir(sid)
    game = read_json(folder / "session.json").get("game") or {}
    champion = row.get("champion")
    if not champion and game.get("player_team"):
        champion = find_champion(*read_events(folder, game["player_team"]))
    if not champion:
        raise HTTPException(409, "이 녹화에서 본인 챔피언을 찾지 못했습니다.")
    map_id = game.get("map_id") or read_json(folder / LINK_FILE).get("map_id")
    return review_deaths(folder, champion, map_id)


@router.get("/recordings/{sid}")
def recording(sid: str):
    folder = session_dir(sid)
    row = known(sid)
    segment = SessionTimeline.load(folder).main_segment
    # 화면은 '영상 시각 - 경기 시각' 을 쓴다
    offset = None if segment is None else round(-segment.offset_ms)
    return {**row, "offset_ms": offset}


def video_path(sid: str) -> Path:
    for path in sorted(session_dir(sid).glob("video.*")):
        if path.suffix in {".mp4", ".webm"} and path.resolve() == path:
            return path
    raise HTTPException(404, "영상 파일이 없습니다.")


@router.api_route("/recordings/{sid}/video", methods=["GET", "HEAD"])
def recording_video(sid: str):
    path = video_path(sid)
    return FileResponse(path, media_type="video/" + path.suffix[1:], headers=HEADERS)


@router.post("/recordings/{sid}/measure")
def measure_recording(sid: str, moment: Moment):
    """저장된 녹화에서 보인 인원과 체력. 큰 영상은 브라우저에서 한 장씩 꺼내면 너무 느리다."""
    return measure(moment, video_images(video_path(sid), moment.decision_ms))


@router.post("/recordings/{sid}/highlights", dependencies=ACT, status_code=202)
def make_highlights(sid: str, body: Highlight, request: Request):
    session_dir(sid)
    s = studio(request)
    if not s.begin(
        lambda: s.finish(highlights=s.highlight(sid, body.champion)),
        phase="highlight",
        kind="highlight",
        session_id=sid,
    ):
        raise HTTPException(409, "이미 다른 영상을 만들고 있습니다.")
    return s.job


@router.post("/recordings/{sid}/feedback", dependencies=ACT, status_code=202)
def make_feedback(sid: str, request: Request):
    session_dir(sid)
    s = studio(request)
    if not s.begin(
        lambda: s.finish(feedback=s.feedback(sid)),
        phase="feedback",
        kind="feedback",
        session_id=sid,
    ):
        raise HTTPException(409, "이미 다른 영상을 만들고 있습니다.")
    return s.job


@router.api_route("/recordings/{sid}/feedback/video", methods=["GET", "HEAD"])
def feedback_file(sid: str):
    session_dir(sid)
    path = artifact_root().resolve() / OUT_DIR / sid / feedback_video.FILE
    if path.resolve() != path or not path.is_file():
        raise HTTPException(404, "피드백 영상이 없습니다.")
    return FileResponse(path, media_type="video/mp4", headers=HEADERS)


@router.api_route("/recordings/{sid}/highlights/{name}", methods=["GET", "HEAD"])
def highlight_video(sid: str, name: str):
    session_dir(sid)
    path = artifact_root().resolve() / OUT_DIR / sid / name
    if not CLIP.fullmatch(name) or path.resolve() != path or not path.is_file():
        raise HTTPException(404, "하이라이트가 없습니다.")
    return FileResponse(path, media_type="video/mp4", headers=HEADERS)


@router.post("/quit", dependencies=ACT)
def quit_app(request: Request):
    """앱과 녹화 프로그램을 함께 끈다. 녹화 중이면 관제가 저장하고 끈다."""
    stop = getattr(request.app.state, "on_exit", None)
    if stop is None:
        raise HTTPException(409, "이 실행 방식에서는 터미널에서 Ctrl+C 로 끄세요.")
    try:
        panel("POST", "/app/shutdown")
    except HTTPException as exc:
        if exc.status_code != 503:  # 꺼져 있는 것은 괜찮다
            raise
    threading.Timer(0.5, stop).start()
    return {"status": "closing"}

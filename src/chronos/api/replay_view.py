"""채점할 때 롤 리플레이에서 장면만 짧게 잘라 두거나 그 장면으로 옮긴다. 판정에는 쓰지 않는다.

롤 클라이언트(LCU, 비공식)로 리플레이를 받아 열고 공식 Replay API 로 시각을 옮긴다.
다른 경기의 리플레이가 열려 있으면 챔피언 구성이 달라 옮기지 않는다.
"""

import re
from collections.abc import Callable
from threading import Event, Lock, Thread
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from chronos.api.match_review import load_review
from chronos.api.video import GAME, HEADERS, local_only
from chronos.recording import scene_clips
from chronos.recording.lcu import LcuClient
from chronos.recording.replay_api import ReplayApi
from chronos.recording.replay_mode import ReplayRecorder

router = APIRouter(prefix="/grading", dependencies=[Depends(local_only)])
SETTING = "EnableReplayApi=1"


def api_enabled() -> bool:
    try:
        text = (GAME.parent.parent / "Config/game.cfg").read_text(
            encoding="utf-8", errors="ignore"
        )
    except (OSError, AttributeError):
        return False
    return bool(re.search(r"(?mi)^\s*EnableReplayApi\s*=\s*1\s*$", text))


class Viewer:
    def __init__(self, connect: Callable[[], LcuClient], api: ReplayApi, **recorder):
        self.connect, self.api, self.options = connect, api, recorder
        self.lock = Lock()
        self.stop = Event()
        self.state = {"match_id": None, "status": "idle", "message": ""}

    def _say(self, status: str, message: str) -> None:
        self.state = {**self.state, "status": status, "message": message}

    def _same_match(self, champions: set[str]) -> bool:
        """열린 리플레이의 챔피언 10명이 이 경기와 같은지. 이름은 읽지 않는다."""
        shown = {
            str(p.get("rawChampionName", "")).split("_")[-1].lower()
            for p in self.api.player_list()
        }
        return bool(shown) and shown == champions

    def show(self, mid: str, champions: set[str], at_ms: int) -> bool:
        return self._start(mid, champions, lambda r, _: self._move(r, at_ms))

    def cut(self, mid: str, champions: set[str], scenes: list) -> bool:
        return self._start(
            mid,
            champions,
            lambda r, opened: self._cut(r, opened, mid, scenes),
        )

    def _start(self, mid: str, champions: set[str], job: Callable) -> bool:
        """이미 다른 요청을 처리 중이면 False."""
        if not self.lock.acquire(blocking=False):
            return False
        self.stop.clear()
        self.state = {
            "match_id": mid,
            "status": "working",
            "message": "리플레이를 준비하고 있습니다. 처음에는 1~3분 걸립니다.",
        }
        Thread(target=self._run, args=(mid, champions, job), daemon=True).start()
        return True

    def _move(self, recorder: ReplayRecorder, at_ms: int) -> None:
        recorder._seek(at_ms / 1000)
        self.api.set_playback(paused=False, speed=1.0)
        self._say("ready", "리플레이를 이 장면으로 옮겼습니다. 롤 창을 보세요.")

    def _cut(self, recorder, opened: bool, mid: str, scenes) -> None:
        try:
            done = scene_clips.cut(
                recorder,
                mid,
                scenes,
                progress=lambda n, total: self._say(
                    "working",
                    f"장면을 자르고 있습니다. {n + 1} / {total} · 끝날 때까지 롤 창을 그대로 두세요.",
                ),
                stopped=self.stop.is_set,
            )
        finally:
            # 사용자가 열어 둔 리플레이는 닫지 않는다
            if opened and recorder.close_game:
                recorder.close_game()
        self._say("ready", f"장면 영상 {done}개를 만들었습니다.")

    def _run(self, mid: str, champions: set[str], job: Callable) -> None:
        try:
            opened = self.api.playback() is None
            recorder = ReplayRecorder(
                self.connect() if opened else None,
                self.api,
                log=lambda _: None,
                **self.options,
            )
            if opened:
                recorder.open_replay(int(mid.removeprefix("KR_")))
            if not self._same_match(champions):
                self._say(
                    "error",
                    "다른 경기의 리플레이가 열려 있습니다. 그 창을 닫고 다시 누르세요.",
                )
                return
            job(recorder, opened)
        except FileNotFoundError:
            self._say("error", "롤 클라이언트를 켜고 로그인한 뒤 다시 누르세요.")
        except RuntimeError as exc:
            self._say("error", str(exc))
        except (OSError, ValueError, KeyError, TypeError):
            self._say("error", "롤 클라이언트와 연결하지 못했습니다. 다시 시도하세요.")
        finally:
            self.lock.release()


viewer = Viewer(LcuClient.from_lockfile, ReplayApi())


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid")
    at_ms: int = Field(ge=0, le=3 * 3_600_000)


Windows = Annotated[list[tuple[int, int]], Field(min_length=1, max_length=200)]


class Cut(BaseModel):
    """비출 대상(챔피언 영문 이름, 또는 팀 전체면 blue·red)마다 자를 구간."""

    model_config = ConfigDict(extra="forbid")
    scenes: dict[str, Windows] = Field(min_length=1, max_length=12)


@router.get("/replay/status")
def status():
    return viewer.state


@router.post("/replay/stop")
def stop():
    viewer.stop.set()
    return viewer.state


def ready(mid: str) -> dict:
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        raise HTTPException(422, "한국 서버 경기 번호(KR_숫자)를 입력하세요.")
    if not api_enabled():
        raise HTTPException(
            409, f"롤 설정 파일 game.cfg 의 [General] 에 {SETTING} 이 필요합니다."
        )
    return load_review(mid)["champions"]


BUSY = "리플레이로 다른 작업을 하고 있습니다. 잠시 기다려 주세요."


@router.post("/{mid}/replay", status_code=202)
def show(mid: str, body: Scene):
    if not viewer.show(mid, set(ready(mid)), body.at_ms):
        raise HTTPException(409, BUSY)
    return viewer.state


@router.post("/{mid}/clips", status_code=202)
def cut(mid: str, body: Cut):
    if any(
        not 0 <= a < b <= a + 120_000 or b > 3 * 3_600_000
        for w in body.scenes.values()
        for a, b in w
    ):
        raise HTTPException(422, "장면 시각이 올바르지 않습니다.")
    champions = ready(mid)
    if set(body.scenes) - {*champions, *scene_clips.SIDES}:
        raise HTTPException(422, "이 경기에 없는 챔피언입니다.")
    scenes = [
        (who, a, b)
        for who, windows in body.scenes.items()
        for a, b in scene_clips.missing(mid, who, windows)
    ]
    if not scenes:
        return {
            "match_id": mid,
            "status": "ready",
            "message": "장면 영상이 이미 모두 있습니다.",
        }
    if not viewer.cut(mid, set(champions), scenes):
        raise HTTPException(409, BUSY)
    return viewer.state


@router.api_route("/{mid}/clips/{name}", methods=["GET", "HEAD"])
def read_clip(mid: str, name: str):
    try:
        path = scene_clips.clip_file(mid, name)
    except ValueError:
        path = None
    if path is None:
        raise HTTPException(404, "장면 영상을 찾을 수 없습니다.")
    return FileResponse(path, media_type="video/webm", headers=HEADERS)

"""전적 검색과 종료 경기 선택. 실제 경기와 합성 예제의 분석 경로를 분리한다."""

import os
import re
from contextlib import contextmanager
from functools import lru_cache
from urllib.parse import quote

import httpx2
from dotenv import dotenv_values
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from chronos.api.video import is_local, playback_kind
from chronos.paths import ROOT

router = APIRouter()
EXAMPLE = "연습생#KR1"
SAMPLES = [
    {
        "id": "fixture_001",
        "champion": "정글 연습",
        "win": True,
        "duration": 1800,
        "kda": [4, 2, 7],
        "queue": "팀 교전",
    },
    {
        "id": "sample_2",
        "champion": "미드 연습",
        "win": False,
        "duration": 1594,
        "kda": [3, 5, 4],
        "queue": "사망 복기",
    },
    {
        "id": "sample_3",
        "champion": "바텀 연습",
        "win": True,
        "duration": 1972,
        "kda": [7, 1, 8],
        "queue": "오브젝트",
    },
]


MAX_START = 995  # 5경기씩 최대 1,000경기
REMEMBERED = 1000  # 서버가 켜져 있는 동안 기억할 경기 수


class Search(BaseModel):
    riot_id: str = Field(min_length=3, max_length=64)
    start: int = Field(default=0, ge=0, le=MAX_START, multiple_of=5)


def api_key():
    local = dotenv_values(ROOT / ".env")
    approved = os.getenv("RIOT_API_ENABLED", local.get("RIOT_API_ENABLED", "false"))
    return (
        (os.getenv("RIOT_API_KEY") or local.get("RIOT_API_KEY"))
        if approved == "true"
        else None
    )


@router.get("/history/config")
def config():
    return {"enabled": bool(api_key()), "example": EXAMPLE}


@lru_cache(maxsize=8)
def champion_names(patch: str) -> dict[str, str]:
    """챔피언 영어 이름 → 한국어 이름. Riot 공개 자료이며 계정 정보를 보내지 않는다."""
    url = f"https://ddragon.leagueoflegends.com/cdn/{patch}.1/data/ko_KR/champion.json"
    response = httpx2.get(url, timeout=5)
    response.raise_for_status()
    # 경기 기록과 이 자료의 대소문자가 다른 챔피언이 있다 (FiddleSticks / Fiddlesticks)
    return {k.lower(): v["name"] for k, v in response.json()["data"].items()}


def korean_name(champion: str | None, version: str) -> str | None:
    """이름표를 못 받으면 None. 전적 조회는 그대로 이어진다."""
    patch = re.match(r"\d+\.\d+(?=\.)", version)
    if not champion or not patch:
        return None
    try:
        return champion_names(patch[0]).get(champion.lower())
    except (httpx2.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return None


def fetch(client, path):
    try:
        r = client.get(path)
        if r.status_code == 404:
            raise HTTPException(404, "Riot ID 또는 경기를 찾지 못했습니다.")
        if r.status_code == 429:
            raise HTTPException(
                429, "요청 한도에 도달했습니다. 잠시 후 다시 시도하세요."
            )
        if r.status_code in (401, 403):
            raise HTTPException(503, "Riot API 키 또는 접근 권한을 확인하세요.")
        r.raise_for_status()
        return r.json()
    except (httpx2.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Riot 데이터 요청에 실패했습니다.") from exc


@contextmanager
def riot_session(riot_id):
    """외부 응답의 필수 구조가 다르면 원본 데이터 없이 오류를 반환한다."""
    try:
        with client_for(riot_id) as client:
            yield client
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise HTTPException(
            502, "Riot 응답에 필요한 경기 정보가 없습니다. 잠시 후 다시 시도하세요."
        ) from exc


def counter(player_data, name):
    value = player_data.get(name)
    if value is None:
        return 0
    if type(value) is not int or value < 0:
        raise ValueError("invalid KDA")
    return value


def riot_client():
    key = api_key()
    if not key:
        raise HTTPException(
            503, "실제 전적 조회가 비활성화되어 있습니다. 예제 계정으로 체험하세요."
        )
    if not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise HTTPException(
            503, "Riot API 키에 공백이나 잘못된 문자가 있습니다. 키를 다시 입력하세요."
        )
    return httpx2.Client(
        base_url="https://asia.api.riotgames.com",
        headers={"X-Riot-Token": key},
        timeout=8,
        follow_redirects=False,
    )


def client_for(riot_id):
    client = riot_client()
    if riot_id.count("#") != 1 or not all(
        v.strip() and v.strip() not in (".", "..") for v in riot_id.split("#")
    ):
        client.close()
        raise HTTPException(422, "게임 이름#태그 형식으로 입력하세요.")
    return client


def account(client, riot_id):
    name, tag = (quote(v.strip(), safe="") for v in riot_id.split("#"))
    uid = fetch(client, f"/riot/account/v1/accounts/by-riot-id/{name}/{tag}")["puuid"]
    if not isinstance(uid, str) or not uid.strip():
        raise ValueError("invalid puuid")
    return uid


def player(info, puuid):
    for p in info["participants"]:
        if p.get("puuid") == puuid:
            return p
    raise HTTPException(404, "선택한 경기에서 해당 플레이어를 찾지 못했습니다.")


def remembered(app) -> dict:
    if not hasattr(app.state, "match_rows"):
        app.state.match_rows = {}
    return app.state.match_rows


def match_row(match, uid) -> dict:
    """경기 하나에서 목록에 보여 줄 값만 뽑는다."""
    info = match["info"]
    p = player(info, uid)
    version = str(info.get("gameVersion") or "")
    return {
        "game_version": version,
        "champion": p.get("championName") or "챔피언 미확인",
        "champion_ko": korean_name(p.get("championName"), version),
        "win": p.get("win") if type(p.get("win")) is bool else None,
        "duration": info.get("gameDuration"),
        "kda": [counter(p, k) for k in ("kills", "deaths", "assists")],
        "queue": {420: "솔로 랭크", 440: "자유 랭크"}.get(info.get("queueId"), "랭크"),
        "date": info.get("gameStartTimestamp") or info.get("gameCreation"),
    }


@router.post("/history")
def history(body: Search, request: Request):
    local = getattr(request.app.state, "local_playback", False) and is_local(request)
    if body.riot_id == EXAMPLE:
        return {
            "sample": True,
            "matches": SAMPLES if not body.start else [],
            "more": False,
        }
    with riot_session(body.riot_id) as client:
        uid = account(client, body.riot_id)
        ids = fetch(
            client,
            f"/lol/match/v5/matches/by-puuid/{uid}/ids?start={body.start}&count=6&type=ranked",
        )
        if not isinstance(ids, list) or not all(
            isinstance(mid, str) and mid for mid in ids
        ):
            raise ValueError("invalid match list")
        # 끝난 경기는 바뀌지 않으므로 다시 요청하지 않는다. 메모리에만 두고 저장하지 않는다
        known = remembered(request.app)
        rows = []
        for mid in ids[:5]:
            row = known.get((uid, mid))
            if row is None:
                row = match_row(fetch(client, f"/lol/match/v5/matches/{mid}"), uid)
                while len(known) >= REMEMBERED:
                    known.pop(next(iter(known)), None)
                known[uid, mid] = row
            kind = playback_kind(mid, row["game_version"]) if local else "desktop"
            rows.append({"id": mid, **row, "playback": kind})
    return {
        "sample": False,
        "matches": rows,
        "more": len(ids) > 5 and body.start < MAX_START,
    }


def review_events(frames, pid):
    cards = []
    for frame in frames:
        for event in frame.get("events") or []:
            kind = event.get("type")
            helpers = event.get("assistingParticipantIds")
            participated = event.get("killerId") == pid or (
                isinstance(helpers, list) and pid in helpers
            )
            if kind == "CHAMPION_KILL" and event.get("victimId") == pid:
                label = "사망 직전 복기"
                message = "사망 전 15초를 되짚어 보세요. 진입하기 전에 아군 합류 경로와 퇴로를 확인할 수 있었나요?"
            elif kind == "CHAMPION_KILL" and participated:
                label = "교전 참여"
                message = "교전 전 15초 동안 아군과 적의 위치를 어디까지 확인했나요? 먼저 진입할 때와 기다릴 때의 위험을 비교해 보세요."
            elif kind == "ELITE_MONSTER_KILL" and participated:
                label = "오브젝트 처치 참여"
                message = "처치 전 15초를 돌아보세요. 시야 확보와 아군 합류 중 어떤 준비가 먼저 끝났나요?"
            else:
                continue
            if type(event.get("timestamp")) is not int or event["timestamp"] < 0:
                continue
            cards.append(
                {
                    "decision_ms": event["timestamp"],
                    "review_start_ms": max(0, event["timestamp"] - 15000),
                    "event_count": 1,
                    "location": label,
                    "mode": "hold",
                    "message": message,
                    "choices": [],
                    "source": "timeline",
                    "scene_id": f"{kind}-{event['timestamp']}",
                }
            )
    # 교전 참여는 연속 처치를 한 구간으로 묶고 사망과 오브젝트는 별도로 유지한다.
    grouped = []
    latest = {}
    for card in sorted(cards, key=lambda item: item["decision_ms"]):
        previous = latest.get(card["location"])
        if previous and card["decision_ms"] - previous["decision_ms"] <= 5000:
            previous["event_count"] += 1
            continue
        latest[card["location"]] = card
        grouped.append(card)
    return grouped[:5]


@router.post("/history/{mid}/review")
def review(mid: str, body: Search):
    if body.riot_id == EXAMPLE:
        kinds = {
            "sample_2": ("CHAMPION_KILL", 720000),
            "sample_3": ("ELITE_MONSTER_KILL", 1450000),
        }
        if mid not in kinds:
            raise HTTPException(404, "예제 경기를 찾지 못했습니다.")
        kind, t = kinds[mid]
        field = "victimId" if kind == "CHAMPION_KILL" else "killerId"
        frames = [{"events": [{"type": kind, "timestamp": t, field: 2}]}]
        pid = 2
    else:
        if not mid.startswith("KR_") or not mid[3:].isascii() or not mid[3:].isdigit():
            raise HTTPException(422, "한국 서버 경기만 지원합니다.")
        with riot_session(body.riot_id) as client:
            uid = account(client, body.riot_id)
            data = fetch(client, f"/lol/match/v5/matches/{mid}/timeline")["info"]
            pid = player(data, uid)["participantId"]
            frames = data["frames"]
            return {"status": "partial", "coaching": review_events(frames, pid)}
    return {"status": "partial", "coaching": review_events(frames, pid)}

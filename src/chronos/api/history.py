"""전적 검색과 종료 경기 선택. 실제 경기와 합성 예제의 분석 경로를 분리한다."""

import os
from urllib.parse import quote

import httpx2
from dotenv import dotenv_values
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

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


class Search(BaseModel):
    riot_id: str = Field(min_length=3, max_length=64)
    start: int = Field(default=0, ge=0, le=95, multiple_of=5)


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


def client_for(riot_id):
    key = api_key()
    if not key:
        raise HTTPException(
            503, "실제 전적 조회가 비활성화되어 있습니다. 예제 계정으로 체험하세요."
        )
    if riot_id.count("#") != 1 or not all(
        v.strip() and v.strip() not in (".", "..") for v in riot_id.split("#")
    ):
        raise HTTPException(422, "게임 이름#태그 형식으로 입력하세요.")
    return httpx2.Client(
        base_url="https://asia.api.riotgames.com",
        headers={"X-Riot-Token": key},
        timeout=8,
        follow_redirects=False,
    )


def account(client, riot_id):
    name, tag = (quote(v.strip(), safe="") for v in riot_id.split("#"))
    return fetch(client, f"/riot/account/v1/accounts/by-riot-id/{name}/{tag}")["puuid"]


def player(info, puuid):
    for p in info["participants"]:
        if p["puuid"] == puuid:
            return p
    raise HTTPException(404, "선택한 경기에서 해당 플레이어를 찾지 못했습니다.")


@router.post("/history")
def history(body: Search):
    if body.riot_id == EXAMPLE:
        return {
            "sample": True,
            "matches": SAMPLES if not body.start else [],
            "more": False,
        }
    with client_for(body.riot_id) as client:
        uid = account(client, body.riot_id)
        ids = fetch(
            client,
            f"/lol/match/v5/matches/by-puuid/{uid}/ids?start={body.start}&count=6&type=ranked",
        )
        rows = []
        for mid in ids[:5]:
            info = fetch(client, f"/lol/match/v5/matches/{mid}")["info"]
            p = player(info, uid)
            rows.append(
                {
                    "id": mid,
                    "champion": p["championName"],
                    "win": p["win"],
                    "duration": info["gameDuration"],
                    "kda": [p["kills"], p["deaths"], p["assists"]],
                    "queue": {420: "솔로 랭크", 440: "자유 랭크"}.get(
                        info["queueId"], "랭크"
                    ),
                    "date": info["gameStartTimestamp"],
                }
            )
    return {"sample": False, "matches": rows, "more": len(ids) > 5 and body.start < 95}


def review_events(frames, pid):
    cards = []
    for frame in frames:
        for event in frame.get("events", []):
            kind = event.get("type")
            if kind == "CHAMPION_KILL" and event.get("victimId") == pid:
                label = "사망 직전 복기"
                message = "사망 전 15초를 되짚어 보세요. 진입하기 전에 아군 합류 경로와 퇴로를 확인할 수 있었나요?"
            elif kind == "ELITE_MONSTER_KILL" and (
                event.get("killerId") == pid
                or pid in (event.get("assistingParticipantIds") or [])
            ):
                label = "오브젝트 처치 참여"
                message = "처치 전 15초를 돌아보세요. 시야 확보와 아군 합류 중 어떤 준비가 먼저 끝났나요?"
            else:
                continue
            cards.append(
                {
                    "decision_ms": event["timestamp"],
                    "location": label,
                    "mode": "hold",
                    "message": message,
                    "choices": [],
                    "source": "timeline",
                    "scene_id": f"{kind}-{event['timestamp']}",
                }
            )
    return cards[:5]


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
        with client_for(body.riot_id) as client:
            uid = account(client, body.riot_id)
            data = fetch(client, f"/lol/match/v5/matches/{mid}/timeline")["info"]
            pid = player(data, uid)["participantId"]
            frames = data["frames"]
    return {"status": "partial", "coaching": review_events(frames, pid)}

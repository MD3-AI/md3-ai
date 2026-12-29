"""종료된 경기 하나를 Riot 기록으로 분석한다. 응답에는 챔피언 이름만 넣고 닉네임은 넣지 않는다."""

import os
import re
from functools import lru_cache
from urllib.parse import quote

import httpx2
from dotenv import dotenv_values
from fastapi import APIRouter, Depends, HTTPException

from chronos.analysis.benchmarks import load
from chronos.analysis.coaching import Skill, read_skills
from chronos.analysis.economy import read_items
from chronos.analysis.fights import MatchView, review_match
from chronos.api.history import fetch, riot_client
from chronos.api.video import find_video, highlights, local_only
from chronos.paths import ROOT
from chronos.recording.scene_clips import saved_clips

router = APIRouter(dependencies=[Depends(local_only)])


@lru_cache(maxsize=2)
def champion_data(version: str) -> dict[str, tuple[str, tuple[Skill, ...]]]:
    """한국어 챔피언 이름과 스킬. Riot 공개 자료이며 경기나 계정 정보를 보내지 않는다."""
    url = f"https://ddragon.leagueoflegends.com/cdn/{version}/data/ko_KR/championFull.json"
    response = httpx2.get(url, timeout=15)
    response.raise_for_status()
    # 경기 기록과 이 자료의 대소문자가 다른 챔피언이 있다 (FiddleSticks / Fiddlesticks)
    return {
        k.lower(): (v["name"], read_skills(v["spells"], k))
        for k, v in response.json()["data"].items()
    }


def champions(match) -> tuple[dict[str, str], dict[str, tuple[Skill, ...]]]:
    patch = re.match(r"(\d+\.\d+)\.", str(match["info"].get("gameVersion")))
    try:
        known = champion_data(patch[1] + ".1") if patch else {}
    except (httpx2.HTTPError, ValueError, KeyError, TypeError):
        known = {}  # 못 받으면 영어 이름과 QWER 만으로 분석한다
    used = {p["championName"] for p in match["info"]["participants"]}
    found = {n: known[n.lower()] for n in used if n.lower() in known}
    return {n: v[0] for n, v in found.items()}, {n: v[1] for n, v in found.items()}


@lru_cache(maxsize=2)
def item_data(version: str) -> dict:
    url = f"https://ddragon.leagueoflegends.com/cdn/{version}/data/ko_KR/item.json"
    response = httpx2.get(url, timeout=15)
    response.raise_for_status()
    return read_items(response.json()["data"])


def items(match) -> dict:
    patch = re.match(r"(\d+\.\d+)\.", str(match["info"].get("gameVersion")))
    try:
        return item_data(patch[1] + ".1") if patch else {}
    except (httpx2.HTTPError, ValueError, KeyError, TypeError):
        return {}  # 못 받으면 아이템 이름이 필요한 조언만 빠진다


def normal():
    """상위 티어 평균. 파일이 없으면 비교 없이 분석한다."""
    local = dotenv_values(ROOT / ".env").get("CHRONOS_BENCHMARKS")
    return load(os.getenv("CHRONOS_BENCHMARKS") or local)


@lru_cache(maxsize=4)
def load_view(mid: str) -> tuple[MatchView, dict]:
    """장면의 사실을 뽑을 때 쓰는 경기 기록과 아이템."""
    with riot_client() as client:
        match = fetch(client, f"/lol/match/v5/matches/{mid}")
        timeline = fetch(client, f"/lol/match/v5/matches/{mid}/timeline")
    return MatchView(match, timeline, *champions(match)), items(match)


@lru_cache(maxsize=20)
def load_review(mid: str) -> dict:
    """끝난 경기 기록은 바뀌지 않으므로 다시 요청하지 않는다. 디스크에는 저장하지 않는다."""
    with riot_client() as client:
        match = fetch(client, f"/lol/match/v5/matches/{mid}")
        timeline = fetch(client, f"/lol/match/v5/matches/{mid}/timeline")
    try:
        # 5:5 협곡만 지원한다: 위치와 오브젝트 해석이 다른 맵과 다르다
        if match["info"].get("mapId") != 11 or len(match["info"]["participants"]) != 10:
            raise HTTPException(422, "소환사의 협곡 5:5 경기만 분석할 수 있습니다.")
        return {
            "match_id": mid,
            **review_match(match, timeline, *champions(match), normal(), items(match)),
        }
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise HTTPException(502, "Riot 응답에 필요한 경기 정보가 없습니다.") from exc


def footage(mid: str) -> dict:
    """이 경기의 영상 중 경기 시각을 아는 구간. 사용자가 볼 때만 쓰고 판정에는 쓰지 않는다."""
    items, unread = [], []
    items += [
        {
            "name": "잘라 둔 장면",
            "url": f"/grading/{mid}/clips/{c['file']}",
            "start_ms": c["start_ms"],
            "end_ms": c["end_ms"],
            "offset_ms": c["offset_ms"],
            "verified": c["verified"],
            "champion": c["champion"],
        }
        for c in saved_clips(mid)
    ]
    recorded = find_video(mid)
    if recorded:
        path, offset = recorded
        if offset is None:
            unread.append(path.name)
        else:
            items.append(
                {
                    "name": "전체 녹화",
                    "url": f"/history/{mid}/video",
                    "start_ms": max(0, round(-offset)),
                    "end_ms": None,  # 끝은 재생기가 영상 길이로 안다
                    "offset_ms": round(offset),
                    "verified": True,
                }
            )
    number = re.compile(rf"KR[-_]{mid[3:]}(?![0-9])", re.IGNORECASE)
    for path in sorted(p for p in highlights() if number.search(p.name)):
        from chronos.vision.clip_clock import clip_spans

        spans = clip_spans(path)
        if not spans:
            unread.append(path.name)
        items += [
            {
                "name": path.name,
                "url": "/highlights/" + quote(path.name),
                "start_ms": round((s.video_start - s.offset) * 1000),
                "end_ms": round((s.video_end - s.offset) * 1000),
                "offset_ms": round(s.offset * 1000),
                "verified": s.verified,
            }
            for s in spans
        ]
    return {"items": items, "unread": unread}


@router.get("/matches/{mid}/footage")
def match_footage(mid: str):
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        raise HTTPException(422, "한국 서버 경기 번호(KR_숫자)를 입력하세요.")
    try:
        return footage(mid)
    except OSError as exc:
        raise HTTPException(503, "영상 폴더를 읽을 수 없습니다.") from exc


@router.get("/matches/{mid}/fights")
def match_fights(mid: str):
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        raise HTTPException(422, "한국 서버 경기 번호(KR_숫자)를 입력하세요.")
    return load_review(mid)

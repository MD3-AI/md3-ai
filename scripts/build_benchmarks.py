"""상위 티어 솔로 랭크 경기로 비교 기준을 만든다. 저장소 밖 파일에 합계만 저장한다.

python scripts/build_benchmarks.py --output <저장소 밖>/benchmarks.json --matches 300

개발 키 한도(2분 100회)보다 느리게 요청한다. 다시 실행하면 이어서 모은다.
계정 식별자와 경기 원본은 메모리에서만 쓰고, 중복 방지용으로 경기 번호의 해시만 남긴다.
"""

import argparse
import hashlib
import json
import os
import random
import re
import time
from pathlib import Path

import httpx2

from chronos.analysis.benchmarks import add_match, empty, load
from chronos.analysis.coaching import Coach
from chronos.analysis.fights import MatchView, place_of
from chronos.api.history import riot_client
from chronos.api.match_review import champions
from chronos.paths import ROOT

KR = "https://kr.api.riotgames.com"
WAIT = 1.35  # 초. 2분에 약 89회


class Riot:
    def __init__(self, client):
        self.client, self.last = client, 0.0

    def get(self, url, **params):
        for _ in range(4):
            time.sleep(max(0, self.last + WAIT - time.monotonic()))
            self.last = time.monotonic()
            try:
                r = self.client.get(url, params=params)
            except httpx2.TransportError:
                time.sleep(5)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(min(120, int(r.headers.get("Retry-After") or 10)))
                continue
            if r.status_code in (401, 403):
                raise SystemExit("Riot 키가 만료됐거나 권한이 없습니다.")
            return r.json() if r.status_code == 200 else None
        return None


def save(path: Path, data) -> None:
    part = path.with_suffix(".part")
    part.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(part, path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--matches", type=int, default=300)
    args = parser.parse_args()
    path = args.output.resolve()
    if path.is_relative_to(ROOT):
        raise SystemExit("저장소 밖 경로를 지정하세요.")
    path.parent.mkdir(parents=True, exist_ok=True)
    data = load(str(path)) or empty()
    seen = set(data.setdefault("seen", []))
    with riot_client() as client:
        riot = Riot(client)
        players = []
        for tier in ("challengerleagues", "grandmasterleagues", "masterleagues"):
            league = (
                riot.get(f"{KR}/lol/league/v4/{tier}/by-queue/RANKED_SOLO_5x5") or {}
            )
            players += [e["puuid"] for e in league.get("entries", []) if e.get("puuid")]
        print(f"상위 티어 {len(players)}명", flush=True)
        random.shuffle(players)
        goal, since = data["matches"] + args.matches, int(time.time()) - 21 * 86_400
        for puuid in players:
            if data["matches"] >= goal:
                break
            ids = riot.get(
                f"/lol/match/v5/matches/by-puuid/{puuid}/ids",
                queue=420,
                count=4,
                startTime=since,
            )
            for mid in ids or []:
                mark = hashlib.sha256(mid.encode()).hexdigest()[:16]
                if mark in seen or data["matches"] >= goal:
                    continue
                match = riot.get(f"/lol/match/v5/matches/{mid}")
                # 다시하기와 이른 항복은 라인전 평균을 왜곡한다
                if not match or match["info"].get("gameDuration", 0) < 15 * 60:
                    continue
                timeline = riot.get(f"/lol/match/v5/matches/{mid}/timeline")
                if not timeline:
                    continue
                view = MatchView(match, timeline, *champions(match))
                patch = re.match(r"\d+\.\d+", str(match["info"].get("gameVersion")))
                add_match(data, view, Coach(view, place_of), patch[0] if patch else "?")
                seen.add(mark)
                if data["matches"] % 10 == 0:
                    data["seen"] = sorted(seen)
                    save(path, data)
                    print(f"{data['matches']}경기", flush=True)
    data["seen"] = sorted(seen)
    save(path, data)
    print(f"끝: {data['matches']}경기, 패치 {data['patches']}")


if __name__ == "__main__":
    main()

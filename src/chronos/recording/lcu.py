"""롤 클라이언트 내부 API(LCU) — 리플레이 모드용 (Role A, Windows 전용).

LCU 는 롤 클라이언트(로그인·로비 프로그램)가 **내 PC 안에서만** 여는 HTTPS 통로다.
Riot 이 공식 지원하지 않는다 (FUTURE_PLAN 10장, 합의 필요). 그래서:
- 끝난 경기의 리플레이 다운로드·보기, 내 계정·경기 참가자 확인에만 쓴다.
- 실패하면 사용자가 클라이언트에서 직접 리플레이를 여는 경로가 남아 있어야 한다.
- 접속 정보(lockfile 비밀번호)와 계정 이름은 출력·저장하지 않는다.
  참가자는 챔피언·팀·'나인지'만 남긴다.

lockfile 위치: 환경변수 `CHRONOS_LOL_DIR`(롤 설치 폴더) → 기본 설치 위치 순서로 찾는다.
"""

from __future__ import annotations

import base64
import json
import os
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_LOL_DIRS = (r"C:\Riot Games\League of Legends",)
REPLAY_BUTTON = {"componentType": "replay-button_match-history"}
TEAM_BY_ID = {100: "blue", 200: "red"}

# (method, url, headers, body) -> (status, 응답 JSON 또는 None)
Transport = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Any]]


@dataclass(frozen=True)
class LcuAuth:
    port: int
    password: str  # 출력 금지

    def __repr__(self) -> str:  # 로그에 비밀번호가 찍히지 않게
        return f"LcuAuth(port={self.port}, password=***)"


@dataclass(frozen=True)
class Participant:
    """경기 참가자 1명. 이름은 남기지 않는다."""

    participant_id: int
    champion_id: int
    champion_alias: str  # Replay API 카메라 고정에 쓰는 영문 이름 (예: LeeSin)
    champion_name: str  # 화면 표시 이름 (예: 리 신)
    team: str  # blue / red
    is_me: bool


@dataclass(frozen=True)
class RecentGame:
    game_id: int
    game_mode: str
    map_id: int
    duration_s: int
    created_ms: int
    champion_name: str | None = None  # 내 챔피언
    win: bool | None = None
    kda: tuple[int, int, int] | None = None


def find_lockfile(env: dict[str, str] | None = None) -> Path | None:
    env = os.environ if env is None else env
    dirs = [env["CHRONOS_LOL_DIR"]] if env.get("CHRONOS_LOL_DIR") else []
    for d in [*dirs, *DEFAULT_LOL_DIRS]:
        p = Path(d) / "lockfile"
        if p.is_file():
            return p
    return None


def parse_lockfile(text: str) -> LcuAuth:
    """`이름:pid:포트:비밀번호:프로토콜` → LcuAuth."""
    parts = text.strip().split(":")
    if len(parts) < 5:
        raise ValueError("lockfile 형식이 다름")
    return LcuAuth(port=int(parts[2]), password=parts[3])


def _urllib_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, Any]:
    # LCU·Replay API 는 자체 서명 인증서를 쓴다 (127.0.0.1 전용이라 검증을 끈다)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=10) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as e:
        return e.code, None


class LcuClient:
    def __init__(self, auth: LcuAuth, transport: Transport = _urllib_transport):
        self._auth = auth
        self._t = transport
        token = base64.b64encode(f"riot:{auth.password}".encode()).decode()
        self._headers = {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
        }

    @classmethod
    def from_lockfile(cls, path: Path | None = None, **kw: Any) -> LcuClient:
        path = path or find_lockfile()
        if path is None:
            raise FileNotFoundError(
                "롤 클라이언트 lockfile 없음 (클라이언트를 켜거나 CHRONOS_LOL_DIR 설정)"
            )
        return cls(parse_lockfile(path.read_text(encoding="utf-8")), **kw)

    def request(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        return self._t(
            method, f"https://127.0.0.1:{self._auth.port}{path}", self._headers, data
        )

    def get(self, path: str) -> Any:
        status, data = self.request("GET", path)
        if status >= 400:
            raise RuntimeError(f"LCU GET {path} → {status}")
        return data

    # ---------------------------------------------------------------- 계정·경기
    def my_puuid(self) -> str:
        return self.get("/lol-summoner/v1/current-summoner")["puuid"]

    def recent_games(self, n: int = 10) -> list[RecentGame]:
        data = self.get(
            f"/lol-match-history/v1/products/lol/current-summoner/matches?begIndex=0&endIndex={n}"
        )
        names = {
            c["id"]: c.get("name")
            for c in self.get("/lol-game-data/assets/v1/champion-summary.json")
        }
        out = []
        for g in data["games"]["games"]:
            # 이 목록의 participants 에는 본인 한 명만 들어 있다
            me = (g.get("participants") or [{}])[0]
            st = me.get("stats") or {}
            kda = tuple(st.get(k) for k in ("kills", "deaths", "assists"))
            out.append(
                RecentGame(
                    game_id=int(g["gameId"]),
                    game_mode=str(g.get("gameMode", "")),
                    map_id=int(g.get("mapId", 0)),
                    duration_s=int(g.get("gameDuration", 0)),
                    created_ms=int(g.get("gameCreation", 0)),
                    champion_name=names.get(me.get("championId")),
                    win=st.get("win"),
                    kda=None if None in kda else kda,
                )
            )
        return out

    def participants(self, game_id: int) -> list[Participant]:
        me = self.my_puuid()
        game = self.get(f"/lol-match-history/v1/games/{game_id}")
        champs = {
            c["id"]: c
            for c in self.get("/lol-game-data/assets/v1/champion-summary.json")
        }
        ids = {
            i["participantId"]: i.get("player", {}).get("puuid") == me
            for i in game.get("participantIdentities", [])
        }
        out = []
        for p in game["participants"]:
            c = champs.get(p["championId"], {})
            out.append(
                Participant(
                    participant_id=int(p["participantId"]),
                    champion_id=int(p["championId"]),
                    champion_alias=str(c.get("alias", "")),
                    champion_name=str(c.get("name", "")),
                    team=TEAM_BY_ID.get(int(p["teamId"]), "unknown"),
                    is_me=ids.get(p["participantId"], False),
                )
            )
        return out

    def timeline(self, game_id: int) -> tuple[float, list[dict[str, Any]]]:
        """(경기 길이 초, 타임라인 frames). 킬 시각·위치·참가자 번호가 있고 이름은 없다."""
        game = self.get(f"/lol-match-history/v1/games/{game_id}")
        data = self.get(f"/lol-match-history/v1/game-timelines/{game_id}")
        return float(game["gameDuration"]), list(data["frames"])

    def map_id(self, game_id: int) -> int | None:
        """경기 맵 번호 (11 = 소환사의 협곡, 12 = 칼바람 나락)."""
        try:
            return int(self.get(f"/lol-match-history/v1/games/{game_id}")["mapId"])
        except (KeyError, TypeError, ValueError):
            return None

    # ---------------------------------------------------------------- 리플레이
    def replay_state(self, game_id: int) -> str:
        """download / downloading / watch / incompatible / missingOrExpired / ..."""
        status, data = self.request("GET", f"/lol-replays/v1/metadata/{game_id}")
        return str((data or {}).get("state", "")) if status < 400 else ""

    def download_replay(self, game_id: int) -> int:
        return self.request(
            "POST", f"/lol-replays/v1/rofls/{game_id}/download", REPLAY_BUTTON
        )[0]

    def watch_replay(self, game_id: int) -> int:
        return self.request(
            "POST", f"/lol-replays/v1/rofls/{game_id}/watch", REPLAY_BUTTON
        )[0]

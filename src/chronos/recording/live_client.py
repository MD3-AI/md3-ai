"""공식 Live Client Data API 기록 (https://127.0.0.1:2999/liveclientdata/allgamedata).

게임 중에는 **저장만** 한다. 분석·화면 표시는 하지 않는다 (설계서 3.2절).

이름 지우기: API 는 킬러·피해자 등을 플레이어 이름(Riot ID)으로 준다.
같은 응답의 플레이어 목록으로 "챔피언 + 팀" 으로 바꾸고 이름은 버린다.
미니언·포탑처럼 플레이어가 아닌 이름은 {"unit": 이름} 으로 둔다.

주의: 이벤트 칸 이름은 Riot 문서 기준이고 실제 게임 응답으로는 아직 확인 전이다
(GPU PC 시험 때 확인).
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

LIVE_CLIENT_URL = "https://127.0.0.1:2999/liveclientdata/allgamedata"
TEAM_MAP = {"ORDER": "blue", "CHAOS": "red"}

# 이벤트 안에서 이름이 들어가는 칸 → 저장할 때 쓸 칸 이름
_NAME_FIELDS = {
    "KillerName": "killer",
    "VictimName": "victim",
    "Recipient": "recipient",
    "Acer": "acer",
}
_NAME_LIST_FIELDS = {"Assisters": "assisters"}
# 플레이어 이름이 들어 있는 플레이어 칸 (이름 → 챔피언 표 만들 때만 쓰고 버림)
_PLAYER_NAME_KEYS = ("riotId", "riotIdGameName", "summonerName")
# 이벤트의 공통 칸 (따로 저장하므로 payload 에는 안 넣음)
_EVENT_META = {"EventID", "EventName", "EventTime"}


def fetch_live_client(timeout_s: float = 0.5) -> dict[str, Any] | None:
    """로컬 게임 클라이언트에 묻는다. 게임 중이 아니면 None.

    게임 클라이언트는 자체 서명 인증서를 쓴다. 127.0.0.1 고정 주소에만 쓰므로
    인증서 검사를 끈다 (Riot 루트 인증서로 검사하는 것은 후속).
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        LIVE_CLIENT_URL, headers={"User-Agent": "chronos-coach-dev/0.1"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s, context=ctx) as r:
            return json.loads(r.read())
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
        return None


def _player_map(data: dict[str, Any]) -> dict[str, dict[str, str]]:
    """플레이어 이름(여러 형태) → {"champion", "team"}."""
    out: dict[str, dict[str, str]] = {}
    for p in data.get("allPlayers", []):
        who = {
            "champion": p.get("championName", "unknown"),
            "team": TEAM_MAP.get(p.get("team", ""), "unknown"),
        }
        for k in _PLAYER_NAME_KEYS:
            if p.get(k):
                out[p[k]] = who
    return out


def _who(name: Any, players: dict[str, dict[str, str]]) -> dict[str, str]:
    if isinstance(name, str) and name in players:
        return dict(players[name])
    if isinstance(name, str) and "#" in name:
        # Riot ID(이름#태그)인데 참가자 표에 없으면 이름을 남기지 않는다 (포탑·몬스터 이름엔 # 없음)
        return {"unit": "unknown_player"}
    return {"unit": str(name)}


def sanitize_event(
    event: dict[str, Any], players: dict[str, dict[str, str]]
) -> dict[str, Any]:
    """이벤트 하나에서 이름을 챔피언·팀으로 바꾼 payload 를 만든다."""
    payload: dict[str, Any] = {}
    for k, v in event.items():
        if k in _EVENT_META:
            continue
        if k in _NAME_FIELDS:
            payload[_NAME_FIELDS[k]] = _who(v, players)
        elif k in _NAME_LIST_FIELDS:
            payload[_NAME_LIST_FIELDS[k]] = [_who(n, players) for n in v or []]
        elif isinstance(v, str) and v in players:
            # 모르는 칸이라도 값이 플레이어 이름이면 지운다 (방어)
            payload[k[:1].lower() + k[1:]] = _who(v, players)
        else:
            payload[k[:1].lower() + k[1:]] = v
    return payload


def player_states(data: dict[str, Any]) -> list[dict[str, Any]]:
    """점수판(Tab)에서 보이는 범위의 플레이어 상태. 이름은 넣지 않는다."""
    out = []
    for p in data.get("allPlayers", []):
        s = p.get("scores", {})
        out.append(
            {
                "champion": p.get("championName", "unknown"),
                "team": TEAM_MAP.get(p.get("team", ""), "unknown"),
                "level": p.get("level"),
                "is_dead": p.get("isDead"),
                "respawn_timer_s": p.get("respawnTimer"),
                "item_ids": [i.get("itemID") for i in p.get("items", [])],
                "kda": [s.get("kills"), s.get("deaths"), s.get("assists")],
                "cs": s.get("creepScore"),
            }
        )
    return out


def self_state(data: dict[str, Any]) -> dict[str, Any] | None:
    """녹화하는 사람 본인 챔피언의 체력·자원·사거리. 본인 화면에 보이는 값만.

    적 쿨타임·적 체력 같은 남의 정보는 넣지 않는다 (Riot 정책).
    """
    cs = data.get("activePlayer", {}).get("championStats")
    if not isinstance(cs, dict):
        return None
    keys = {
        "currentHealth": "current_health",
        "maxHealth": "max_health",
        "resourceType": "resource_type",
        "resourceValue": "resource_value",
        "resourceMax": "resource_max",
        "attackRange": "attack_range",
        "moveSpeed": "move_speed",
    }
    out = {new: cs.get(old) for old, new in keys.items() if old in cs}
    level = data.get("activePlayer", {}).get("level")
    if level is not None:
        out["level"] = level
    return out or None


def active_player_side(data: dict[str, Any]) -> tuple[str | None, str | None]:
    """녹화하는 사람의 (팀, 챔피언). 이름은 비교에만 쓰고 저장하지 않는다."""
    me = data.get("activePlayer", {})
    names = {me.get(k) for k in _PLAYER_NAME_KEYS if me.get(k)}
    for p in data.get("allPlayers", []):
        if any(p.get(k) in names for k in _PLAYER_NAME_KEYS):
            return TEAM_MAP.get(p.get("team", "")), p.get("championName")
    return None, None


@dataclass
class LiveClientPoller:
    """1초마다 Live Client 를 읽어 game_events / clock 줄을 만든다."""

    fetch: Callable[[], dict[str, Any] | None]
    clock_ms: Callable[[], int]
    emit_event: Callable[[dict[str, Any]], None]
    emit_clock: Callable[[dict[str, Any]], None]
    video_start_t_ms: Callable[[], int | None]
    player_state_every_ms: int = 10_000
    clock_every_ms: int = 10_000
    on_availability: Callable[[int, bool], None] | None = None
    player_team: str | None = None
    player_champion: str | None = None
    last_game_time_ms: int | None = None  # 화면 표시용 (마지막으로 읽은 게임 시각)
    _last_event_id: int = -1
    _available: bool | None = None
    _next_state_ms: int = 0
    _next_clock_ms: int = 0
    stats: dict[str, int] = field(default_factory=lambda: {"polls": 0, "ok": 0})

    def poll_once(self) -> None:
        data = self.fetch()
        t = self.clock_ms()
        self.stats["polls"] += 1
        ok = data is not None and "gameData" in data
        if ok != self._available:
            if self.on_availability:
                self.on_availability(t, ok)
            self._available = ok
        if not ok:
            return
        assert data is not None
        self.stats["ok"] += 1

        game_ms = round(float(data["gameData"].get("gameTime", 0.0)) * 1000)
        self.last_game_time_ms = game_ms
        self.emit_event({"t_ms": t, "kind": "game_time", "game_time_ms": game_ms})

        if self.player_team is None:
            self.player_team, self.player_champion = active_player_side(data)

        players = _player_map(data)
        for ev in data.get("events", {}).get("Events", []):
            eid = ev.get("EventID", -1)
            if eid <= self._last_event_id:
                continue
            self._last_event_id = eid
            self.emit_event(
                {
                    "t_ms": t,
                    "kind": "event",
                    "event_id": eid,
                    "event_name": ev.get("EventName", "unknown"),
                    "event_time_ms": max(
                        0, round(float(ev.get("EventTime", 0)) * 1000)
                    ),
                    "payload": sanitize_event(ev, players),
                }
            )

        me = self_state(data)
        if me is not None:
            self.emit_event(
                {
                    "t_ms": t,
                    "kind": "self_state",
                    "game_time_ms": game_ms,
                    "payload": me,
                }
            )

        if game_ms >= self._next_state_ms:
            self.emit_event(
                {"t_ms": t, "kind": "player_state", "players": player_states(data)}
            )
            self._next_state_ms = game_ms + self.player_state_every_ms

        start = self.video_start_t_ms()
        if start is not None and t >= start and game_ms >= self._next_clock_ms:
            self.emit_clock(
                {
                    "t_ms": t,
                    "video_time_ms": t - start,
                    "game_time_ms": game_ms,
                    "source": "live_client",
                }
            )
            self._next_clock_ms = game_ms + self.clock_every_ms

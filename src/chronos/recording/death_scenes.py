"""녹화한 판에서 본인이 죽은 장면을 모아 직전 상황과 되풀이된 점을 적는다 (언어 모델 없음).

게임이 주는 공식 기록(처치 이벤트, 본인 체력)만 읽으므로 칼바람처럼 교전 판정을 하지 않는 맵에서도 쓴다.
판단 시점은 죽기 4초 전이다. 그 뒤의 일은 결과로만 적고 조언의 근거로 쓰지 않는다.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from pathlib import Path
from typing import Any

from chronos.recording.session_format import GAME_EVENTS_FILE, iter_jsonl

DECIDE_MS = 4_000  # 죽기 몇 초 전을 판단 시점으로 볼지. 정해 둔 값이며 실측한 것은 아니다
ALLY_MS = 15_000  # 죽기 전 이 시간 안에 먼저 죽은 아군을 센다
LOW_HP, VERY_LOW_HP = 50, 25
STALE_MS = 3_000  # 체력 기록이 이보다 오래됐으면 모르는 것으로 둔다
REPEAT = 3  # 이만큼 되풀이되면 따로 짚는다
ARAM = 12


def _read(folder: Path) -> tuple[list[tuple[int, dict]], list[tuple[int, int]]]:
    kills, health = [], []
    for _, r in iter_jsonl(folder / GAME_EVENTS_FILE):
        p = r.get("payload") or {}
        if r.get("kind") == "event" and r.get("event_name") == "ChampionKill":
            if r.get("event_time_ms") is not None:
                kills.append((int(r["event_time_ms"]), p))
        elif r.get("kind") == "self_state" and r.get("game_time_ms") is not None:
            now, top = p.get("current_health"), p.get("max_health")
            if now is not None and top:
                health.append((int(r["game_time_ms"]), round(100 * now / top)))
    return sorted(kills, key=lambda k: k[0]), sorted(health)


def _advice(hp: int | None, fallen: list[str], aram: bool) -> list[dict[str, str]]:
    out = []
    if hp is not None and hp <= LOW_HP:
        very = hp <= VERY_LOW_HP
        out.append(
            {
                "do": "싸움에서 빠져 체력부터 채우기"
                if very
                else "앞으로 나가지 않고 아군 뒤에서 싸우기",
                "record": f"죽기 4초 전 내 체력 {hp}%",
                "when": "회복 팩이나 아군의 회복을 기다릴 수 있을 때"
                if aram
                else "귀환하거나 포탑 근처로 물러날 길이 있을 때",
                "pro": "한 번 맞고 바로 죽는 일을 줄임",
                "con": "그동안 아군이 한 명 적은 채로 싸움",
            }
        )
    if fallen:
        out.append(
            {
                "do": "아군이 쓰러지면 먼저 물러나 다시 모이기",
                "record": f"직전에 먼저 죽은 아군: {', '.join(fallen)}",
                "when": "살아 있는 아군과 떨어져 있거나 앞을 막아 줄 아군이 없을 때",
                "pro": "불리한 인원으로 이어 싸우지 않음",
                "con": "체력이 적은 상대를 놓칠 수 있음",
            }
        )
    return out


def review_deaths(folder: Path, me: str, map_id: int | None = None) -> dict[str, Any]:
    """me 는 처치 기록에 나오는 챔피언 이름."""
    kills, health = _read(folder)
    times = [t for t, _ in health]
    victims = [(t, p.get("victim") or {}) for t, p in kills]
    deaths = []
    for t, p in kills:
        victim = p.get("victim") or {}
        if victim.get("champion") != me:
            continue
        at = max(0, t - DECIDE_MS)
        i = bisect_right(times, at) - 1
        hp = health[i][1] if i >= 0 and at - times[i] <= STALE_MS else None
        team = victim.get("team")
        fallen = team and [
            v["champion"]
            for u, v in victims
            if t - ALLY_MS <= u <= at
            and v.get("champion") not in (None, me)
            and v.get("team") == team
        ]
        deaths.append(
            {
                "ms": t,
                "decision_ms": at,
                "killer": (p.get("killer") or {}).get("champion"),
                "helpers": len(p.get("assisters") or []),
                "hp": hp,
                "fallen_allies": fallen or [],
                "advice": _advice(hp, fallen or [], map_id == ARAM),
            }
        )
    return {
        "champion": me,
        "map_id": map_id,
        "deaths": deaths,
        "patterns": _patterns(deaths),
    }


def _patterns(deaths: list[dict[str, Any]]) -> list[dict[str, str]]:
    out = []
    known = [d for d in deaths if d["hp"] is not None]
    low = sum(d["hp"] <= LOW_HP for d in known)
    if low >= REPEAT:
        out.append(
            {
                "text": f"죽기 4초 전 체력이 이미 {LOW_HP}% 이하였던 적이 {len(known)}번 중 {low}번입니다.",
                "do": "체력이 절반 아래면 앞으로 나가기 전에 회복할 방법부터 찾아보세요.",
            }
        )
    fallen = sum(bool(d["fallen_allies"]) for d in deaths)
    if fallen >= REPEAT:
        out.append(
            {
                "text": f"아군이 먼저 쓰러진 직후에 죽은 적이 {len(deaths)}번 중 {fallen}번입니다.",
                "do": "아군이 쓰러지면 추격하지 말고 먼저 물러날지 정해 보세요.",
            }
        )
    killers = Counter(d["killer"] for d in deaths if d["killer"])
    if killers and (top := killers.most_common(1)[0])[1] >= REPEAT:
        out.append(
            {
                "text": f"{top[0]}에게 {top[1]}번 죽었습니다.",
                "do": f"{top[0]}의 위치를 모를 때는 도망갈 때 쓸 스킬을 아껴 두세요.",
            }
        )
    return out

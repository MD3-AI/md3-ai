"""상위 티어 경기의 평균과 비교한다. 경기 번호·계정·닉네임 없이 합계만 저장한다.

평균과 다르다고 틀린 플레이는 아니다. 상대, 조합, 승패의 영향을 분리하지 않는다.
"""

from __future__ import annotations

import json
from math import sqrt
from pathlib import Path
from typing import Any

from chronos.analysis.coaching import KEYS, clock, slots, tip

# 스킬이 만드는 표식(UNDEFINED)은 와드로 세지 않는다
WARDS = {"YELLOW_TRINKET", "BLUE_TRINKET", "SIGHT_WARD", "CONTROL_WARD"}
ROLE_NAMES = {
    "TOP": "탑", "JUNGLE": "정글", "MIDDLE": "미드", "BOTTOM": "원딜", "UTILITY": "서포터",
}  # fmt: skip
MIN_CHAMPION, MIN_ROLE, MIN_DEATHS = 20, 50, 30


def _stat(view, pid: int, minute: int) -> dict[str, Any]:
    for f in view.frames:
        if round(f["timestamp"] / 60_000) == minute:
            return (f.get("participantFrames") or {}).get(str(pid)) or {}
    return {}


def _cs(view, pid: int, minute: int) -> int | None:
    s = _stat(view, pid, minute)
    if not s:
        return None
    return (s.get("minionsKilled") or 0) + (s.get("jungleMinionsKilled") or 0)


def measure(view, coach, pid: int) -> dict[str, float]:
    """한 선수의 값. 기록이 없는 항목은 넣지 않는다."""
    out = {"cs10": _cs(view, pid, 10), "cs14": _cs(view, pid, 14)}
    buys = [t for t in view.bought[pid] if t > 90_000]
    out["back"] = min(buys) / 60_000 if buys else None
    out["wards14"] = sum(
        e["type"] == "WARD_PLACED"
        and e.get("creatorId") == pid
        and e.get("wardType") in WARDS
        and e["timestamp"] <= 14 * 60_000
        for e in view.events
    )
    return {k: v for k, v in out.items() if v is not None}


def first_max(coach, pid: int) -> int | None:
    """가장 먼저 5레벨을 찍은 기본 스킬."""
    count = [0, 0, 0]
    for _, slot in sorted(coach.ranks.get(pid, [])):
        if slot < 3:
            count[slot] += 1
            if count[slot] == 5:
                return slot
    return None


def empty() -> dict[str, Any]:
    return {"version": 1, "matches": 0, "patches": {}, "groups": {}, "skills": {}}


def add_match(data: dict[str, Any], view, coach, patch: str) -> None:
    data["matches"] += 1
    data["patches"][patch] = data["patches"].get(patch, 0) + 1
    for p in view.players.values():
        if p.role not in ROLE_NAMES:
            continue
        values = measure(view, coach, p.pid)
        for group in (p.role, f"{p.key}|{p.role}"):
            rows = data["groups"].setdefault(group, {})
            for k, v in values.items():
                n, total, square = rows.get(k, (0, 0, 0))
                rows[k] = [n + 1, total + v, square + v * v]
        skill = data["skills"].setdefault(p.key, {"max": {}, "death": {}})
        top = first_max(coach, p.pid)
        if top is not None:
            by_role = skill["max"].setdefault(p.role, [0, 0, 0])
            by_role[top] += 1
    for k in view.kills:
        if "victimDamageDealt" not in k:
            continue
        pid, at = k["victimId"], k["timestamp"]
        landed = {slot for _, slot in slots(k["victimDamageDealt"])}
        death = data["skills"].setdefault(
            view.players[pid].key, {"max": {}, "death": {}}
        )["death"]
        for slot in range(4):
            if coach.rank(pid, slot, at) and not coach.cooling(pid, slot, at):
                n, hit = death.get(KEYS[slot], (0, 0))
                death[KEYS[slot]] = [n + 1, hit + (slot in landed)]


def load(path: str | None) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == 1 else None


def landed_rate(data, key: str, slot: int) -> tuple[int, float] | None:
    """상위 티어에서 이 챔피언이 죽기 전에 그 스킬을 맞힌 비율."""
    n, hit = ((data or {}).get("skills", {}).get(key, {}).get("death", {})).get(
        KEYS[slot], (0, 0)
    )
    return (n, hit / n) if n >= MIN_DEATHS else None


def _normal(data, player, metric: str):
    """챔피언 자료가 충분하면 챔피언 평균, 아니면 역할 평균."""
    label = ROLE_NAMES[player.role]
    for group, least, name in (
        (f"{player.key}|{player.role}", MIN_CHAMPION, f"{player.name} {label}"),
        (player.role, MIN_ROLE, label),
    ):
        n, total, square = data["groups"].get(group, {}).get(metric, (0, 0, 0))
        if n >= least:
            mean = total / n
            return name, n, mean, sqrt(max(0.0, square / n - mean * mean))
    return None


def compare(data, view, coach, pid: int, where) -> list[dict[str, str]]:
    """평균에서 표준편차 이상 벗어난 것만 말한다."""
    player = view.players[pid]
    if not data or player.role not in ROLE_NAMES:
        return []
    mine, out = measure(view, coach, pid), []

    def gap(metric, sign):
        normal = _normal(data, player, metric)
        if metric not in mine or not normal or not normal[3]:
            return None
        return normal if sign * (mine[metric] - normal[2]) >= normal[3] else None

    late = next((m for m in ("cs14", "cs10") if gap(m, -1)), None)
    if late and player.role != "UTILITY":
        name, n, mean, _ = gap(late, -1)
        end = int(late[2:])
        busy = {
            k["timestamp"] // 60_000 + 1 for k in view.kills if pid in view.involved(k)
        }
        gains = [
            (_cs(view, pid, m) - _cs(view, pid, m - 1), m)
            for m in range(3, end + 1)
            if m not in busy
            and _cs(view, pid, m) is not None
            and _cs(view, pid, m - 1) is not None
        ]
        worst = sorted([g for g in sorted(gains)[:3] if g[0] <= 4], key=lambda g: g[1])
        spots = ", ".join(
            f"{m - 1}~{m}분 +{g}({where(pid, m) or '위치 미확인'})" for g, m in worst
        )
        out.append(
            tip(
                "compare",
                player.name,
                f"{end}분 CS {mine[late]}, 상위 티어 {name} 평균 {mean:.0f} ({n}명)",
                f"처치에 관여하지 않은 시간 중 가장 많이 비운 구간은 {spots}예요. 그때 "
                f"{'캠프' if player.role == 'JUNGLE' else '웨이브'}를 먼저 먹고 움직였는지 확인하세요."
                if worst
                else "크게 비운 한 구간보다 매분 조금씩 놓친 차이예요. 견제보다 막타를 먼저 챙기고, 움직이기 전에 웨이브나 캠프를 먼저 정리하세요.",
            )
        )
    back = gap("back", 1)
    if back:
        out.append(
            tip(
                "compare",
                player.name,
                f"첫 귀환 구매 {clock(mine['back'] * 60_000)}, 상위 티어 {back[0]} 평균 {clock(back[2] * 60_000)} ({back[1]}명)",
                "첫 캠프 한 바퀴를 돌고 갱킹 각이 없으면 바로 귀환해 정글 아이템부터 올리세요. 늦게 갈수록 두 번째 바퀴도 함께 늦어져요."
                if player.role == "JUNGLE"
                else "아이템 없이 오래 버틴 편이에요. 웨이브를 상대 포탑에 넣은 순간이 오면 체력이 남아 있어도 귀환해 아이템 차이를 먼저 만드세요.",
            )
        )
    wards = gap("wards14", -1)
    if wards:
        out.append(
            tip(
                "compare",
                player.name,
                f"14분까지 와드 {mine['wards14']}개, 상위 티어 {wards[0]} 평균 {wards[2]:.0f}개 ({wards[1]}명)",
                "장신구 와드가 가득 찬 채로 두지 마세요. 웨이브를 밀어 넣은 직후가 강가에 와드를 두고 돌아오기 가장 안전한 때예요.",
            )
        )
    counts = (
        data["skills"].get(player.key, {}).get("max", {}).get(player.role, [0, 0, 0])
    )
    top, chosen = max(range(3), key=lambda i: counts[i]), first_max(coach, pid)
    total = sum(counts)
    if (
        chosen is not None
        and total >= MIN_CHAMPION
        and counts[top] >= 0.75 * total
        and chosen != top
    ):
        out.append(
            tip(
                "compare",
                player.name,
                f"{coach.skill(pid, chosen)}부터 5레벨, 상위 티어 {player.name}의 {counts[top] / total:.0%}는 {coach.skill(pid, top)}부터 ({total}명)",
                f"이유가 있는 선택이 아니었다면 {KEYS[top]}를 먼저 올려 보세요.",
            )
        )
    return out[:3]

"""라인전, 정글 동선, 오브젝트 준비를 경기 타임라인으로 평가한다.

위치와 CS는 1분마다 기록된다. 그 사이의 움직임, 웨이브 위치, 와드 위치는 알 수 없으므로
말하지 않는다. 기준값은 사람 채점 전 실험값이다.
"""

from __future__ import annotations

from collections import Counter
from itertools import groupby
from typing import Any

from chronos.analysis.benchmarks import WARDS, compare
from chronos.analysis.coaching import LANE_OF, Coach, clock, josa, scene, tip
from chronos.analysis.fights import (
    BLUE,
    RED,
    UNSPENT,
    MatchView,
    other,
    place_of,
)

LANE_END = 14  # 분
# 제압 스킬이 있어도 먼저 들어가지 않고 뒤에서 돕는 서포터
ENCHANTERS = {
    "janna", "karma", "lulu", "milio", "nami", "renata", "seraphine", "sona", "soraka",
    "yuumi", "zilean",
}  # fmt: skip
FAR_SECONDS = 20  # 오브젝트까지 이보다 가까웠으면 늦었다고 말하지 않는다
LANE_GAP = 500  # 골드
ROLES = {"TOP": "탑", "MIDDLE": "미드", "BOTTOM": "원딜", "UTILITY": "서포터"}
PITS = {"드래곤": (9_866, 4_414), "바론": (5_007, 10_471)}
RESPAWN_MS = {"드래곤": 300_000, "바론": 360_000}


class Phases:
    def __init__(self, view: MatchView, coach: Coach, rows=(), normal=None):
        self.coach, self.rows, self.normal = coach, rows, normal
        self.view = view
        self.by_minute = {round(f["timestamp"] / 60_000): f for f in view.frames}

    def stat(self, pid: int, minute: int) -> dict[str, Any]:
        frame = self.by_minute.get(minute) or {}
        return (frame.get("participantFrames") or {}).get(str(pid)) or {}

    def cs(self, pid: int, minute: int) -> int:
        s = self.stat(pid, minute)
        return (s.get("minionsKilled") or 0) + (s.get("jungleMinionsKilled") or 0)

    def gold(self, pid: int, minute: int) -> int:
        return self.stat(pid, minute).get("totalGold") or 0

    def where(self, pid: int, minute: int) -> str | None:
        return place_of(self.stat(pid, minute).get("position"))

    def role(self, team: int, role: str) -> int | None:
        return next(
            (
                p.pid
                for p in self.view.players.values()
                if (p.team, p.role) == (team, role)
            ),
            None,
        )

    def lanes(self, team: int) -> list[dict[str, Any]]:
        end = min(LANE_END, max(self.by_minute, default=0))
        rows = []
        for role, label in ROLES.items():
            me, foe = self.role(team, role), self.role(other(team), role)
            if (
                me is None
                or foe is None
                or not self.stat(me, end)
                or not self.stat(foe, end)
            ):
                continue
            rows.append(self._lane(me, foe, label, end))
        return rows

    def _lane(self, me: int, foe: int, label: str, end: int) -> dict[str, Any]:
        view = self.view
        name, enemy = view.players[me].name, view.players[foe].name
        gold = self.gold(me, end) - self.gold(foe, end)
        cs = self.cs(me, end) - self.cs(foe, end)
        early = [k for k in view.kills if k["timestamp"] <= end * 60_000]
        deaths = [k for k in early if k["victimId"] == me]
        # 같은 원인으로 죽은 장면은 하나로 묶고, CS 손해가 큰 원인 두 개만 고른다
        causes: dict[str, list] = {}
        for k in deaths:
            lost, t = self._death(me, foe, k)
            causes.setdefault(t["do"], []).append((lost, t))
        worst = sorted(causes.values(), key=lambda g: -sum(n for n, _ in g))[:2]
        advice = [
            {
                **g[0][1],
                "when": " / ".join(t["when"] for _, t in g),
                "clips": [c for _, t in g for c in t["clips"]],
            }
            for g in worst
        ]
        team = view.players[me].team
        roams = []
        for fight in view.fights():
            if fight.start <= end * 60_000 and any(
                view.players[k["victimId"]].team == team for k in fight.kills
            ):
                roams += [
                    {**t, "clips": [scene(fight.start, fight.end)]}
                    for t in self.coach.roams(fight, team)
                    if t["who"] == name
                ]
        side = "blue" if team == BLUE else "red"
        skills = []
        for row in self.rows:
            for t in row[side]["advice"] if row["start_ms"] <= end * 60_000 else []:
                if t["kind"] != "skill" or t["who"] != name:
                    continue
                at = clock(row["start_ms"])
                when = t["when"] if t["when"].startswith(at) else f"{at} {t['when']}"
                same = next((a for a in skills if a["do"] == t["do"]), None)
                if same:
                    same["when"] += " / " + when
                    same["clips"] = same["clips"] + t["clips"]
                else:
                    skills.append({**t, "when": when})
        advice += skills[:2]
        advice += roams[:2]
        advice += compare(self.normal, view, self.coach, me, self.where)
        plates = sum(
            e.get("killerId") == me
            for e in view.events
            if e["type"] == "TURRET_PLATE_DESTROYED"
        )
        if gold >= LANE_GAP and plates == 0 and label != "서포터":
            advice.append(
                tip(
                    "lane",
                    name,
                    f"{end}분 골드 {gold:+,}인데 직접 깬 포탑 방패 0개",
                    f"{josa(enemy, '이', '가')} 죽거나 귀환하면 바로 귀환하지 말고, 웨이브를 포탑에 넣어 방패 하나를 깬 뒤 귀환하세요.",
                )
            )
        return {
            "grade": "good"
            if gold >= LANE_GAP
            else "bad"
            if gold <= -LANE_GAP
            else "even",
            "title": f"{label} · {name} 대 {enemy}",
            "why": [f"{end}분 골드 {gold:+,}, CS {cs:+d}"],
            "advice": advice,
        }

    def _death(self, me: int, foe: int, kill) -> tuple[int, dict[str, str]]:
        """죽은 자리와 앞뒤 CS로 본 웨이브 관리. 웨이브 위치는 죽은 자리로 추정한다."""
        view, at = self.view, kill["timestamp"]
        m, team = at // 60_000, view.players[me].team
        lane = LANE_OF[view.players[me].role]
        place = place_of(kill.get("position"))
        lost = 0
        if self.stat(me, m) and self.stat(me, m + 2):
            lost = (self.cs(foe, m + 2) - self.cs(foe, m)) - (
                self.cs(me, m + 2) - self.cs(me, m)
            )
        if view.players[me].role == "UTILITY":
            lost = 0
        cost = f", 이후 2분 CS {-lost:+d}" if lost > 0 else ""
        jungler = self.role(other(team), "JUNGLE")
        name = view.players[me].name
        support = view.players[me].role == "UTILITY"
        if support and jungler in view.involved(kill):
            hunter = josa(view.players[jungler].name, "이", "가")
            return 0, tip(
                "lane",
                name,
                f"{clock(at)} {hunter} 온 {place} 싸움에서 죽음",
                f"{hunter} 안 보이면 먼저 들어가지 마세요. 와드는 싸움이 난 뒤가 아니라 웨이브가 "
                "상대 쪽으로 갈 때 강가 입구에 두고, 원딜 옆으로 돌아와 있으세요.",
                scene(at),
            )
        if support and place not in (lane, "아래쪽 정글·강"):
            when = f"{clock(at)} 바텀을 떠나 {place}에서 죽음"
            do = (
                "바텀 웨이브가 상대 포탑에 들어간 뒤에 떠나고, 도착할 때 같이 싸울 아군이 있는지 먼저 확인하세요. "
                "둘 중 하나라도 아니면 원딜 옆에 있는 편이 나아요."
            )
            return 0, tip("lane", name, when, do, scene(at))
        if support and (
            view.players[me].key in ENCHANTERS
            or not any(s.hard_cc for s in view.players[me].kit[:3])
        ):
            when = f"{clock(at)} {place}에서 죽음"
            do = (
                "원딜보다 앞에 서지 마세요. 상대가 들어오는 스킬을 쓴 뒤에 치유나 보호막을 쓰면 "
                "먼저 물리지 않고 같은 효과를 낼 수 있어요."
            )
            return 0, tip("lane", name, when, do, scene(at))
        if support:
            when = f"{clock(at)} {place}에서 죽음"
            do = (
                "먼저 들어갈 때는 원딜이 바로 때릴 수 있는 거리인지 확인하세요. 첫 스킬이 빗나갔으면 "
                "이어서 붙지 말고 미니언 뒤로 물러나 다음 쿨을 기다리세요."
            )
            return 0, tip("lane", name, when, do, scene(at))
        if jungler in view.involved(kill) and place == lane:
            seen = self.coach.seen(jungler, at)
            hunter = josa(view.players[jungler].name, "이", "가")
            if seen and place_of(seen[1]["position"]) != place:
                before = place_of(seen[1]["position"])
                when = f"{clock(at)} {hunter} {clock(seen[0])} {before}에서 {josa(place, '으로', '로')} 와서 죽음{cost}"
                do = (
                    f"{hunter} {before}에서 안 보이면 {max(1, (at - seen[0]) // 1000)}초 안에 올 수 있었어요. "
                    "사라진 순간 막타를 포기하더라도 우리 포탑 쪽으로 빠지고, 지나오는 강가 입구에 와드를 두세요."
                )
            else:
                when = (
                    f"{clock(at)} {hunter} 이미 {place} 근처에 있다가 들어와 죽음{cost}"
                )
                do = "정글이 근처에 머무는 동안에는 웨이브를 밀지 말고 우리 포탑 앞에서 막타만 먹으세요. 밀면 도망갈 거리가 길어져요."
            return lost, tip("lane", name, when, do, scene(at))
        if place != lane:
            when = f"{clock(at)} {josa(lane, '을', '를')} 비우고 {place}에서 죽음{cost}"
            do = "라인을 비우기 전에 웨이브를 상대 포탑까지 밀어 두세요. 아직 못 밀었으면 가지 말고 핑으로 알려 주기만 하세요."
            return lost, tip("lane", name, when, do, scene(at))
        mine, theirs = view.level(me, at), view.level(foe, at)
        if foe in view.involved(kill) and mine < theirs and not support:
            when = f"{clock(at)} 레벨 {mine}:{theirs}일 때 {josa(view.players[foe].name, '과', '와')} 싸우다 죽음{cost}"
            if mine < 6 <= theirs:
                ult = self.coach.skill(foe, 3)
                do = (
                    f"상대만 {josa(str(ult), '을', '를')} 쓸 수 있을 때 싸웠어요. 상대가 곧 6레벨이 될 것 같으면 "
                    "그 웨이브는 포기하고 물러섰다가, 나도 6레벨이 된 뒤 라인에 붙으세요."
                )
            else:
                do = (
                    "레벨이 낮으면 체력도 스킬 피해도 낮아요. 경험치만 받을 수 있는 거리로 물러서고, "
                    "레벨이 같아질 때까지 먼저 스킬을 쓰지 마세요."
                )
            return lost, tip("lane", name, when, do, scene(at))
        p = kill["position"]
        forward = (p["x"] + p["y"] > 14_800) == (team == BLUE)
        if forward:
            when = f"{clock(at)} 상대 쪽 라인까지 나가서 죽음{cost}"
            do = (
                "웨이브를 상대 포탑까지 밀었으면 더 싸우지 말고 빠지세요. "
                "다음 웨이브를 우리 포탑 앞에서 받으면 상대가 CS를 먹으러 멀리 나와야 해서, "
                "그때 싸우는 편이 안전해요."
            )
        else:
            when = f"{clock(at)} 우리 쪽 라인에서 죽음{cost}"
            do = (
                "우리 포탑 근처에서는 먼저 싸움을 걸지 말고 "
                "막타만 먹다가, 상대가 막타를 치려고 멈추는 순간에만 짧게 때리세요. 여기서 죽으면 몰려온 웨이브의 CS를 다 놓쳐요."
            )
        return lost, tip("lane", name, when, do, scene(at))

    def jungle(self, team: int) -> dict[str, Any] | None:
        me, foe = self.role(team, "JUNGLE"), self.role(other(team), "JUNGLE")
        end = min(LANE_END, max(self.by_minute, default=0))
        if (
            me is None
            or foe is None
            or not self.stat(me, end)
            or not self.stat(foe, end)
        ):
            return None
        view = self.view
        gold = self.gold(me, end) - self.gold(foe, end)
        cs = self.cs(me, end) - self.cs(foe, end)
        minutes = range(1, end + 1)
        spots = [(m, self.where(me, m)) for m in minutes if self.where(me, m)]
        route = []
        for spot, group in groupby(spots, key=lambda x: x[1]):
            ms = [m for m, _ in group]
            route.append(
                f"{ms[0]}분 {spot}" if len(ms) == 1 else f"{ms[0]}~{ms[-1]}분 {spot}"
            )
        acts = [k["timestamp"] for k in view.kills if me in view.involved(k)] + [
            o.at_ms for o in view.objectives if o.team == team
        ]
        idle = [
            m
            for m in minutes
            if m >= 3
            and self.cs(me, m) - self.cs(me, m - 1) <= 2
            and not any((m - 1) * 60_000 <= t < m * 60_000 for t in acts)
        ]
        name, enemy = view.players[me].name, view.players[foe].name
        advice = self._cross(me, foe, end)
        for m in idle[:2]:
            advice.append(
                tip(
                    "jungle",
                    name,
                    f"{m - 1}~{m}분 {self.where(me, m - 1)} → {self.where(me, m)}, 캠프도 처치도 없음",
                    "갱킹이 안 될 것 같으면 기다리지 말고 가장 가까운 캠프로 바로 가세요. "
                    "1분이면 캠프 두 개를 먹을 시간이에요.",
                )
            )
        merged: dict[str, dict[str, Any]] = {}
        for t in advice:
            if t["do"] in merged:
                merged[t["do"]]["when"] += " / " + t["when"]
                merged[t["do"]]["clips"] += t["clips"]
            else:
                merged[t["do"]] = t
        advice = list(merged.values())
        advice += compare(self.normal, view, self.coach, me, self.where)
        why = [
            f"{end}분 {enemy}보다 골드 {gold:+,}, CS {cs:+d}",
            "1분마다 있던 곳: " + " → ".join(route),
        ]
        grade = "good" if gold >= LANE_GAP else "bad" if gold <= -LANE_GAP else "even"
        title = f"정글 · {view.players[me].name} 대 {view.players[foe].name}"
        return {"grade": grade, "title": title, "why": why, "advice": advice}

    def _cross(self, me: int, foe: int, end: int) -> list[dict[str, str]]:
        """상대 정글이 한쪽에 나타났을 때 반대편에서 얻은 것."""
        view, out = self.view, []
        side = {
            "탑 라인": "아래쪽",
            "위쪽 정글·강": "아래쪽",
            "바텀 라인": "위쪽",
            "아래쪽 정글·강": "위쪽",
        }
        last = -120_000
        for k in view.kills:
            at, place = k["timestamp"], place_of(k.get("position"))
            if at > end * 60_000 or place not in side or at - last < 120_000:
                continue
            if view.players[k["victimId"]].team != view.players[me].team:
                continue
            if foe not in view.involved(k) or me in view.involved(k):
                continue
            m = at // 60_000
            if not self.stat(me, m + 1):
                continue
            last, opposite, spot = at, side[place], self.where(me, m)
            if side.get(spot) == opposite:
                out.append(
                    tip(
                        "jungle",
                        view.players[me].name,
                        f"{clock(at)} {josa(view.players[foe].name, '이', '가')} {place}에 나타남, {m}:00에 나도 같은 쪽({spot})",
                        "가까이 있었으니 역갱을 노릴 수 있었어요. 캠프를 먹기 전에 그 라인의 체력과 웨이브를 보고, "
                        "우리 라인이 밀고 있으면 강가 수풀에서 먼저 기다리세요.",
                        scene(at),
                    )
                )
                continue
            got = self.cs(me, m + 1) - self.cs(me, m)
            if got >= 8:  # 이미 캠프를 먹고 있었으면 고칠 것이 없다
                continue
            pit, spawn = (
                ("드래곤", 5) if opposite == "아래쪽" else ("공허 유충이나 전령", 8)
            )
            start = (
                f"빼앗거나, 나와 있으면 {josa(pit, '을', '를')} 시작하세요."
                if m >= spawn
                else "빼앗으세요."
            )
            out.append(
                tip(
                    "jungle",
                    view.players[me].name,
                    f"{clock(at)} {josa(view.players[foe].name, '이', '가')} {place}에 나타남, 이때 나는 {self.where(me, m)} (그 1분 CS +{got})",
                    f"상대 정글이 {place}에 보인 순간 {opposite} 상대 정글은 비어요. 따라가지 말고 "
                    f"{opposite} 캠프를 {start}",
                    scene(at),
                )
            )
        return out[:2]

    def objectives(self, team: int) -> list[dict[str, Any]]:
        """드래곤·바론마다 30초 전 준비 상태와 다음에 나오는 시각."""
        rows = []
        view = self.view
        taken: Counter[int] = Counter()
        for o in view.objectives:
            if o.name not in PITS:
                continue
            coming, wait = o.name, RESPAWN_MS[o.name]
            if o.name == "드래곤":
                taken[o.team] += 1
                if max(taken.values()) >= 4:  # 한 팀이 네 마리를 먹으면 다음은 장로다
                    coming, wait = "장로 드래곤", 360_000
            before, again = o.at_ms - 30_000, o.at_ms + wait
            x, y = PITS[o.name]
            mine, down = o.team == team, view.dead(team, before)
            # 준비할 시각 전에 끝난 경기에서는 다음 오브젝트를 말하지 않는다
            comes = again - 90_000 <= max(self.by_minute, default=0) * 60_000
            next_up = f"다음 {josa(coming, '은', '는')} {clock(again)} 이후"
            advice = []
            if not mine:
                advice += self._late(team, down, before, {"x": x, "y": y}, o)
            wards = [self._wards(t, o.at_ms) for t in (team, other(team))]
            if comes and not mine and wards[0] < wards[1]:
                advice.append(
                    tip(
                        "map",
                        "서포터, 정글",
                        f"나오기 전 90초 동안 와드 설치·제거 {wards[0]}번, 상대 {wards[1]}번 (맵 전체)",
                        f"{next_up}예요. {clock(again - 90_000)}에 제어 와드를 사서 나와 {clock(again - 60_000)}까지 "
                        "입구 와드를 먼저 지우세요. 시야가 있으면 들어오는 상대를 먼저 볼 수 있어요.",
                        scene(o.at_ms),
                    )
                )
            soul = [t for t in (team, other(team)) if taken[t] == 3]
            if (
                comes
                and o.name == "드래곤"
                and taken[o.team] == 3
                and coming == "드래곤"
            ):
                who = "양 팀 모두" if len(soul) == 2 else "우리가" if mine else "상대가"
                advice.insert(
                    0,
                    tip(
                        "gain",
                        "팀 전체",
                        f"{who} 드래곤 3마리, {next_up}",
                        f"다음 드래곤을 먹으면 영혼을 얻는 싸움이에요. {clock(again - 90_000)}에 라인을 밀고 귀환해 "
                        f"골드를 다 쓰고, {clock(again - 45_000)}까지 다섯 명이 모이세요.",
                    ),
                )
            elif (
                comes and not advice and (not rows or coming != o.name)
            ):  # 매번 되풀이하지 않는다
                advice.append(
                    tip(
                        "gain",
                        "팀 전체",
                        next_up,
                        f"{clock(again - 90_000)}에 미드와 가까운 라인 웨이브를 밀고 귀환, {clock(again - 45_000)}까지 도착하세요. "
                        "밀지 않고 모이면 싸우는 동안 웨이브가 우리 포탑을 때려요.",
                    )
                )
            rows.append(
                {
                    "at_ms": o.at_ms,
                    "grade": "good" if mine else "bad",
                    "title": f"{clock(o.at_ms)} {o.name} {'획득' if mine else '내줌'}",
                    "why": [],
                    "advice": advice,
                }
            )
        return rows

    def _wards(self, team: int, at: int) -> int:
        """직전 90초에 둔 와드와 지운 와드. 위치는 기록에 없다."""
        ids = {p.pid for p in self.view.players.values() if p.team == team}
        return sum(
            e.get({"WARD_PLACED": "creatorId", "WARD_KILL": "killerId"}.get(e["type"]))
            in ids
            for e in self.view.events
            if at - 90_000 <= e["timestamp"] <= at and e.get("wardType") in WARDS
        )

    def _late(self, team, down, before, pit, o) -> list[dict[str, str]]:
        """30초 전 기준으로 제때 도착할 수 없던 아군 중 가장 먼 사람."""
        far = []
        for p in self.view.players.values():
            seen = self.coach.seen(p.pid, before)
            if (
                p.team == team
                and p.pid not in down
                and seen
                and before - seen[0] <= 30_000
            ):
                sec = self.coach.travel(seen[1], pit)
                if sec >= FAR_SECONDS and seen[0] + sec * 1000 > before:
                    far.append((sec, p, seen))
        if not far:
            return []
        sec, p, (at, stat) = max(far, key=lambda x: x[0])
        gold = stat.get("currentGold") or 0
        shop = f" {gold:,}골드도 쓰지 않은 상태였어요." if gold >= UNSPENT else ""
        return [
            tip(
                "map",
                p.name,
                f"{clock(at)}에 {place_of(stat['position'])}, {o.name}까지 걸어서 약 {sec}초 (직선 기준)",
                f"{clock(o.at_ms)}에 싸우려면 늦어도 {clock(o.at_ms - (sec + 15) * 1000)}에는 출발했어야 해요. "
                f"그 전에 웨이브를 한 번 밀어 두고 움직이세요.{shop}",
                scene(o.at_ms),
            )
        ]

    def review(self) -> dict[str, Any]:
        return {
            side: {
                "lanes": self.lanes(team),
                "jungle": self.jungle(team),
                "objectives": self.objectives(team),
            }
            for side, team in (("blue", BLUE), ("red", RED))
        }

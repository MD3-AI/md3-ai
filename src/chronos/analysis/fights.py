"""경기 타임라인 → 교전별 판정과 조언. 두 팀을 같은 기준으로 본다.

두 가지를 따로 판정한다.
- 조건: 싸우기 전에 화면과 점수판으로 알 수 있는 살아 있는 인원·레벨, 그리고 실제 참여 인원
- 결과: 처치와 그 뒤 60초 안에 얻거나 내준 오브젝트. 사후 평가에만 쓴다

모든 문장은 기록에서 계산한 값으로 만든다. 기준값은 사람 채점 전 실험값이다.
기록에 없는 것: 스킬을 쓴 시각, 시야, 빗나간 스킬, 처치가 없는 교전, 분 사이의 위치.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from math import hypot
from typing import Any

from chronos.analysis.benchmarks import landed_rate
from chronos.analysis.coaching import Coach, Skill, clock, scene, tip
from chronos.analysis.haste import Haste

BLUE, RED = 100, 200
GAP_MS = 15_000  # 처치 사이가 이보다 길면 다른 교전
NEAR = 4_000  # 게임 좌표. 이보다 먼 처치는 다른 교전
CHASE = 7_000  # 같은 선수가 이어서 싸웠으면 이 거리까지 한 교전
AFTER_MS = 60_000
UNSPENT = 1_500
# 레벨별 기본 부활 시간(초). 후반 증가분은 넣지 않아 실제보다 짧을 수 있다
RESPAWN = (10, 10, 12, 12, 14, 16, 20, 25, 28, 32, 35, 37, 40, 42, 45, 47, 50, 52)
MONSTERS = {
    "DRAGON": ("드래곤", 1.0),
    "BARON_NASHOR": ("바론", 2.0),
    "RIFTHERALD": ("전령", 1.0),
    "HORDE": ("공허 유충", 0.5),
}
LANES = {"TOP_LANE": "탑", "MID_LANE": "미드", "BOT_LANE": "바텀"}


@dataclass(frozen=True)
class Player:
    pid: int
    team: int
    name: str
    role: str = ""
    kit: tuple[Skill, ...] = ()
    key: str = ""  # 언어와 상관없는 챔피언 이름


@dataclass(frozen=True)
class Objective:
    at_ms: int
    team: int  # 얻은 팀
    name: str
    value: float


@dataclass
class Fight:
    kills: list[dict[str, Any]]
    members: dict[int, set[int]] = field(
        default_factory=lambda: {BLUE: set(), RED: set()}
    )

    @property
    def start(self) -> int:
        return self.kills[0]["timestamp"]

    @property
    def end(self) -> int:
        return self.kills[-1]["timestamp"]


class MatchView:
    def __init__(
        self,
        match: Mapping[str, Any],
        timeline: Mapping[str, Any],
        names: Mapping[str, str] | None = None,
        kits: Mapping[str, tuple[Skill, ...]] | None = None,
    ):
        names = names or {}
        self.players = {
            p["participantId"]: Player(
                p["participantId"],
                p["teamId"],
                names.get(p["championName"], p["championName"]),
                p.get("teamPosition") or "",
                (kits or {}).get(p["championName"], ()),
                p["championName"].lower(),
            )
            for p in match["info"]["participants"]
        }
        self.frames = timeline["info"]["frames"]
        events = [e for f in self.frames for e in f.get("events") or []]
        self.events = events
        self.kills = sorted(
            (
                e
                for e in events
                if e["type"] == "CHAMPION_KILL" and e.get("victimId") in self.players
            ),
            key=lambda e: e["timestamp"],
        )
        self.levels = defaultdict(list)
        self.bought = defaultdict(list)
        for e in events:
            if e["type"] == "LEVEL_UP":
                self.levels[e["participantId"]].append((e["timestamp"], e["level"]))
            elif e["type"] == "ITEM_PURCHASED":
                self.bought[e["participantId"]].append(e["timestamp"])
        self.objectives = sorted(self._objectives(events), key=lambda o: o.at_ms)

    @staticmethod
    def _objectives(events):
        for e in events:
            if e["type"] == "ELITE_MONSTER_KILL" and e.get("monsterType") in MONSTERS:
                if e.get("killerTeamId") in (BLUE, RED):
                    name, value = MONSTERS[e["monsterType"]]
                    yield Objective(e["timestamp"], e["killerTeamId"], name, value)
            elif e["type"] == "BUILDING_KILL" and e.get("teamId") in (BLUE, RED):
                lane = LANES.get(e.get("laneType"), "")
                kind = "포탑" if e.get("buildingType") == "TOWER_BUILDING" else "억제기"
                yield Objective(
                    e["timestamp"], other(e["teamId"]), f"{lane} {kind}", 1.0
                )

    def level(self, pid: int, at_ms: int) -> int:
        return max((lv for t, lv in self.levels[pid] if t <= at_ms), default=1)

    def respawn_at(self, kill: Mapping[str, Any]) -> int:
        level = min(18, max(1, self.level(kill["victimId"], kill["timestamp"])))
        return kill["timestamp"] + RESPAWN[level - 1] * 1000

    def dead(self, team: int, at_ms: int) -> dict[int, int]:
        """그 순간 죽어 있던 선수 → 예상 부활 시각."""
        return {
            k["victimId"]: self.respawn_at(k)
            for k in self.kills
            if k["timestamp"] < at_ms < self.respawn_at(k)
            and self.players[k["victimId"]].team == team
        }

    def unspent(self, pid: int, at_ms: int) -> int | None:
        """직전 분 기록의 보유 골드. 그 뒤에 물건을 샀으면 알 수 없다."""
        frame = max(
            (f for f in self.frames if f["timestamp"] <= at_ms),
            key=lambda f: f["timestamp"],
            default=None,
        )
        if frame is None or any(
            frame["timestamp"] <= t <= at_ms for t in self.bought[pid]
        ):
            return None
        return (
            (frame.get("participantFrames") or {}).get(str(pid), {}).get("currentGold")
        )

    def involved(self, kill: Mapping[str, Any]) -> set[int]:
        ids = {kill.get("killerId"), kill["victimId"]}
        ids |= set(kill.get("assistingParticipantIds") or [])
        for key in ("victimDamageReceived", "victimDamageDealt"):
            ids |= {h.get("participantId") for h in kill.get(key) or []}
        return ids & set(self.players)

    def fights(self) -> list[Fight]:
        done: list[Fight] = []
        for kill in self.kills:
            for fight in reversed(done):
                if any(
                    kill["timestamp"] - k["timestamp"] <= GAP_MS
                    and (
                        _distance(k, kill) <= NEAR
                        or (
                            _distance(k, kill) <= CHASE
                            and self.involved(k) & self.involved(kill)
                        )
                    )
                    for k in fight.kills
                ):
                    fight.kills.append(kill)
                    break
            else:
                done.append(Fight([kill]))
        for fight in done:
            for kill in fight.kills:
                for pid in self.involved(kill):
                    fight.members[self.players[pid].team].add(pid)
        return sorted(done, key=lambda f: f.start)


def other(team: int) -> int:
    return RED if team == BLUE else BLUE


def _distance(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    p, q = a.get("position"), b.get("position")
    if not p or not q:
        return 0.0
    return hypot(p["x"] - q["x"], p["y"] - q["y"])


def place_of(p: Mapping[str, Any] | None) -> str | None:
    if not p:
        return None
    x, y = p["x"], p["y"]
    if x + y < 7_500:
        return "블루 팀 본진 근처"
    if x + y > 22_000:
        return "레드 팀 본진 근처"
    if abs(x - y) < 2_000:
        return "미드"
    if (x < 2_600 and y > 5_000) or (y > 12_300 and x < 10_000):
        return "탑 라인"
    if (y < 2_600 and x > 5_000) or (x > 12_300 and y < 10_000):
        return "바텀 라인"
    return "위쪽 정글·강" if y > x else "아래쪽 정글·강"


class FightReview:
    """교전 하나를 한 팀의 입장에서 본다."""

    def __init__(
        self,
        view: MatchView,
        fight: Fight,
        team: int,
        next_start: int | None,
        coach: Coach,
    ):
        self.coach = coach
        self.view, self.fight, self.team, self.enemy = view, fight, team, other(team)
        self.lost = [k for k in fight.kills if self._team(k["victimId"]) == team]
        self.won = [k for k in fight.kills if self._team(k["victimId"]) == self.enemy]
        until = min(fight.end + AFTER_MS, next_start or fight.end + AFTER_MS)
        after = [o for o in view.objectives if fight.start <= o.at_ms <= until]
        self.gained = [o for o in after if o.team == team]
        self.given = [o for o in after if o.team == self.enemy]
        before = fight.start - 1
        self.dead_us = view.dead(team, before)
        self.dead_them = view.dead(self.enemy, before)
        self.alive = (5 - len(self.dead_us), 5 - len(self.dead_them))
        self.joined = (len(fight.members[team]), len(fight.members[self.enemy]))
        self.level = (self._level(team), self._level(self.enemy))

    def _team(self, pid):
        return self.view.players[pid].team

    def _name(self, pid):
        return self.view.players[pid].name

    def _level(self, team):
        ids = self.fight.members[team]
        if not ids:
            return None
        return sum(self.view.level(p, self.fight.start) for p in ids) / len(ids)

    @property
    def level_gap(self) -> float:
        return self.level[0] - self.level[1] if None not in self.level else 0.0

    def condition(self) -> int:
        score = 0
        for gap, margin in (
            (self.joined[0] - self.joined[1], 1),
            (self.alive[0] - self.alive[1], 1),
            (self.level_gap, 1),
        ):
            score += (gap >= margin) - (gap <= -margin)
        return (score > 0) - (score < 0)

    def result(self) -> int:
        score = len(self.won) - len(self.lost)
        score += sum(o.value for o in self.gained) - sum(o.value for o in self.given)
        return (score > 0) - (score < 0)

    def verdict(self) -> tuple[str, str]:
        condition, result = self.condition(), self.result()
        if result > 0:
            if condition < 0:
                return "good", "이득이지만 위험했던 교전"
            return "good", "좋은 교전"
        if result < 0:
            if condition < 0:
                return "bad", "피했어야 할 교전"
            if condition > 0:
                return "bad", "할 만했지만 실행이 아쉬운 교전"
            return "bad", "손해 본 교전"
        return "even", "주고받은 교전"

    def _missed(self) -> tuple[str, str, str] | None:
        """이긴 뒤 상대가 비어 있는데 얻은 것이 없으면 쓸 수 있던 시간을 알려 준다."""
        end = self.fight.end + 1
        down, ours = self.view.dead(self.enemy, end), self.view.dead(self.team, end)
        if self.result() <= 0 or self.gained or len(down) - len(ours) < 2:
            return None
        window = round((min(down.values()) - end) / 1000)
        if window < 20:
            return None
        # 다른 곳에서 바로 아군이 죽었으면 오브젝트를 먹을 여유가 있었다고 볼 수 없다
        if any(
            self._team(k["victimId"]) == self.team
            and end <= k["timestamp"] <= end + 20_000
            for k in self.view.kills
        ):
            return None
        text = (
            f"첫 상대가 살아나기까지 약 {window}초가 있었지만 60초 안에 얻은 오브젝트가 없었어요. "
            "더 쫓지 말고 가장 가까운 포탑이나 드래곤·바론으로 바로 가고, 둘 다 멀면 상대 정글을 먹고 귀환하세요."
        )
        when = f"상대 {len(down)}명이 죽고 우리는 {5 - len(ours)}명이 살아 있을 때"
        return "gain", when, text

    def weight(self) -> float:
        return len(self.fight.kills) + sum(o.value for o in [*self.gained, *self.given])

    def to_dict(self) -> dict[str, Any]:
        grade, title = self.verdict()
        advice = self.coach.fight(self)
        more = self._missed()
        if more:
            end = self.fight.end
            advice.append(tip(more[0], "팀 전체", *more[1:], scene(end, end + 12_000)))
        return {"grade": grade, "title": title, "why": [], "advice": advice}


def _merge_repeats(rows: list[dict[str, Any]]) -> None:
    """같은 말은 가장 큰 교전에 한 번만 보여 주고, 되풀이된 시각과 장면을 함께 붙인다."""
    for side in ("blue", "red"):
        found: dict[tuple[str, ...], list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        for row in rows:
            for t in row[side]["advice"]:
                # 확인할 항목은 할 말이 모두 같으므로 스킬까지 같아야 되풀이다
                topic = t["when"].split("까지 ")[-1] if t["kind"] == "check" else ""
                found.setdefault((t["kind"], t["who"], t["do"], topic), []).append(
                    (row, t)
                )
        dropped = set()
        for (kind, *_), same in found.items():
            minor = [t.pop("minor", False) for _, t in same]
            if len(same) == 1:
                if minor[0]:  # 한 번뿐인 흔한 연계
                    dropped.add(id(same[0][1]))
                continue
            _, keep = max(same, key=lambda x: x[0]["weight"])
            rest = [(row, t) for row, t in same if t is not keep]
            dropped |= {id(t) for _, t in rest}
            times = ", ".join(clock(row["start_ms"]) for row, _ in rest)
            word = "통함" if kind == "good" else "나옴"
            keep["when"] += f" · 이 경기에서 {len(same)}번 {word} (다른 때: {times})"
            keep["clips"] = [c for _, t in same for c in t["clips"]]
        for row in rows:
            row[side]["advice"] = [
                t for t in row[side]["advice"] if id(t) not in dropped
            ]


def review_match(
    match: Mapping[str, Any],
    timeline: Mapping[str, Any],
    names: Mapping[str, str] | None = None,
    kits: Mapping[str, tuple[Skill, ...]] | None = None,
    normal: Mapping[str, Any] | None = None,
    items: Mapping[int, Any] | None = None,
) -> dict[str, Any]:
    view = MatchView(match, timeline, names, kits)
    coach = Coach(
        view,
        place_of,
        lambda key, slot: landed_rate(normal, key, slot),
        Haste(view, match, items),
    )
    fights = view.fights()
    rows = []
    for i, fight in enumerate(fights):
        later = [f.start for f in fights[i + 1 :] if f.start > fight.end]
        pair = {
            t: FightReview(view, fight, t, min(later, default=None), coach)
            for t in (BLUE, RED)
        }
        rows.append(
            {
                "start_ms": fight.start,
                "end_ms": fight.end,
                "place": place_of(fight.kills[0].get("position")) or "위치 미확인",
                "weight": pair[BLUE].weight(),
                # 처치·도움·피해 기록에 나온 사람. 그때 화면에 보인 인원이 아니다
                "members": {
                    side: sorted(view.players[p].name for p in fight.members[team])
                    for side, team in (("blue", BLUE), ("red", RED))
                },
                "blue": pair[BLUE].to_dict(),
                "red": pair[RED].to_dict(),
            }
        )
    _merge_repeats(rows)
    # phases 가 이 모듈의 MatchView 를 쓰므로 여기서 불러온다
    from chronos.analysis.economy import Economy
    from chronos.analysis.phases import Phases

    phases = Phases(view, coach, rows, normal).review()
    healed = {
        p["participantId"]: p.get("totalHeal") or 0
        for p in match["info"]["participants"]
    }
    economy = Economy(view, items, healed)
    for side, team in (("blue", BLUE), ("red", RED)):
        phases[side]["economy"] = economy.review(team)

    return {
        # 전적 검색에서 고른 챔피언(영어 이름)을 화면 이름으로 잇는다
        "champions": {p.key: p.name for p in view.players.values()},
        "compared": {k: (normal or {}).get(k) for k in ("matches", "patches")},
        "phases": phases,
        "teams": {
            side: [p.name for p in view.players.values() if p.team == team]
            for side, team in (("blue", BLUE), ("red", RED))
        },
        "fights": rows,
    }

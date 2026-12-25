"""라인전, 정글 동선, 오브젝트 준비를 합성 타임라인으로 확인한다."""

from chronos.analysis.coaching import read_skills
from chronos.analysis.fights import review_match

ROLES = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")
MATCH = {
    "info": {
        "participants": [
            {
                "participantId": i + 1,
                "teamId": 100 if i < 5 else 200,
                "championName": f"C{i + 1}",
                "teamPosition": ROLES[i % 5],
            }
            for i in range(10)
        ]
    }
}
RIVER = {"x": 9800, "y": 4400}
TOP = {"x": 1500, "y": 12000}


def run(events=(), rate=None, spots=None, minutes=16):
    rate, spots, frames = rate or {}, spots or {}, []
    for m in range(minutes):
        stats = {}
        for i in range(1, 11):
            cs = m * rate.get(i, 6)
            stats[str(i)] = {
                "minionsKilled": cs, "jungleMinionsKilled": 0,
                "totalGold": 500 + cs * 25, "currentGold": 0,
                "position": spots.get(i, RIVER),
            }  # fmt: skip
        now = [e for e in events if m * 60_000 <= e["timestamp"] < (m + 1) * 60_000]
        frames.append(
            {"timestamp": m * 60_000, "participantFrames": stats, "events": now}
        )
    return review_match(MATCH, {"info": {"frames": frames}})


def kill(t, killer, victim, helpers=()):
    return {
        "type": "CHAMPION_KILL", "timestamp": t, "killerId": killer,
        "victimId": victim, "assistingParticipantIds": list(helpers), "position": TOP,
        "victimDamageReceived": [
            {"participantId": killer, "magicDamage": 100, "spellSlot": 3, "basic": False}
        ],
    }  # fmt: skip


DRAGON = {
    "type": "ELITE_MONSTER_KILL", "timestamp": 640_000,
    "killerTeamId": 200, "monsterType": "DRAGON",
}  # fmt: skip


def text(row):
    return " ".join(
        [*row["why"], *(a["who"] + a["when"] + a["do"] for a in row["advice"])]
    )


MID = {"x": 7400, "y": 7400}


def test_lane_death_reads_wave_side_and_enemy_jungler():
    solo = kill(300_000, 6, 1) | {"position": {"x": 3000, "y": 13500}}
    gank = kill(510_000, 6, 1, [7])
    top = run([solo, gank], {1: 4, 6: 9}, {7: MID})["phases"]["blue"]["lanes"][0]
    assert top["grade"] == "bad" and top["why"] == ["14분 골드 -1,750, CS -70"]
    assert "상대 쪽 라인까지 나가서 죽음, 이후 2분 CS -10" in text(top)
    assert "C7가 8:00 미드에서 탑 라인으로 와서 죽음" in text(top)


def test_missing_laner_asks_for_ping_then_follow_or_push():
    away = kill(310_000, 8, 1)
    near = {3: {"x": 5000, "y": 9500}, 8: MID}
    fight = run([away], spots=near)["fights"][0]["blue"]
    assert "C3" in text({"why": [], **fight}) and "미아핑" in str(fight)
    assert "바로 따라가" in str(fight)
    far = run([away], spots={3: {"x": 12000, "y": 1500}, 8: MID})
    assert "따라가면 늦어요" in str(far["fights"][0]["blue"])
    assert "미아핑" in text(far["phases"]["blue"]["lanes"][1])
    # 이미 죽어 있었으면 맞라이너에게 말하지 않는다
    dead = run([kill(305_000, 9, 3) | {"position": MID}, away], spots=near)
    assert "미아핑" not in str(dead["fights"][1]["blue"])


def test_jungle_idle_minutes_and_cross_map():
    same = run([kill(330_000, 7, 1)], {}, {2: TOP})["phases"]["blue"]["jungle"]
    assert "역갱" in text(same) and "드래곤을 시작" not in text(same)
    j = run([kill(330_000, 7, 1)], {2: 0}, {2: RIVER})["phases"]["blue"]["jungle"]
    assert "1~14분 아래쪽 정글·강" in text(j) and "2~3분" in text(j)
    assert "5:30 C7가 탑 라인에 나타남" in text(j) and "드래곤을 시작" in text(j)


def test_objective_names_who_had_to_leave_earlier():
    far = run([DRAGON], spots={1: TOP})["phases"]
    (row,) = far["blue"]["objectives"]
    assert row["grade"] == "bad" and "C1" in text(row) and "출발했어야" in text(row)
    assert "15:40" in text(far["red"]["objectives"][0])


def test_short_game_has_no_crash():
    assert run(minutes=3)["phases"]["blue"]["jungle"]


def test_skill_markers_are_not_wards():
    ward = {"type": "WARD_PLACED", "timestamp": 600_000, "creatorId": 6}
    marker = [ward | {"wardType": "UNDEFINED"}, DRAGON]
    assert "와드" not in text(run(marker)["phases"]["blue"]["objectives"][0])
    real = [ward | {"wardType": "SIGHT_WARD"}, DRAGON]
    assert "0번, 상대 1번" in text(run(real)["phases"]["blue"]["objectives"][0])


def test_support_is_not_told_to_last_hit():
    bot = {"position": {"x": 13500, "y": 3000}}
    lanes = run([kill(300_000, 10, 5) | bot])["phases"]["blue"]["lanes"]
    assert lanes[3]["title"].startswith("서포터")
    assert "막타" not in text(lanes[3]) and "원딜" in text(lanes[3])
    ganked = run([kill(300_000, 10, 5, [7]) | bot])["phases"]["blue"]["lanes"][3]
    assert "막타" not in text(ganked) and "C7가 안 보이면" in text(ganked)


def test_level_gap_and_early_dragon():
    up = {"type": "LEVEL_UP", "timestamp": 250_000, "participantId": 6, "level": 6}
    top = run([up, kill(300_000, 6, 1)])["phases"]["blue"]["lanes"][0]
    assert "레벨 1:6" in text(top) and "상대만 R" in text(top)
    j = run([kill(180_000, 7, 1)], {2: 0}, {2: RIVER})["phases"]["blue"]["jungle"]
    assert "아래쪽 캠프를 빼앗으세요" in text(j) and "드래곤" not in text(j)


def test_elder_comes_after_the_fourth_dragon():
    four = [DRAGON | {"timestamp": 300_000 + i * 200_000} for i in range(4)]
    last = run(four, minutes=22)["phases"]["red"]["objectives"][-1]
    assert "장로 드래곤은 21:00" in text(last)


def test_a_player_who_may_have_been_there_is_not_called_absent():
    """피해를 주지 않은 사람은 현장에 있어도 기록에 없다. 실제 영상에서 확인한 오류다."""
    beside = {"x": 1900, "y": 11500}
    fight = run([kill(310_000, 8, 1)], spots={3: beside, 8: MID})["fights"][0]["blue"]
    assert "C3" not in [a["who"] for a in fight["advice"]]
    bottom = {"x": 12000, "y": 1500}
    healer = run([kill(310_000, 10, 1)], spots={5: MID, 10: bottom})
    assert "C5" not in [a["who"] for a in healer["fights"][0]["blue"]["advice"]]


def test_soul_point_is_announced_once():
    three = [DRAGON | {"timestamp": 300_000 + i * 300_000} for i in range(3)]
    rows = run(three, minutes=22)["phases"]["blue"]["objectives"]
    assert "상대가 드래곤 3마리" in text(rows[2]) and "영혼" in text(rows[2])
    assert "영혼" not in text(rows[0]) + text(rows[1])


def test_arriving_during_the_fight_is_not_absence():
    far = {"x": 5000, "y": 9500}
    frames = run([kill(310_000, 8, 1)], spots={3: far, 8: MID})
    assert "C3" in str(frames["fights"][0]["blue"])
    late = kill(355_000, 8, 1)  # 5초 뒤 기록에서 C3 가 현장에 있다
    moved = run_moving([late], 3, far, TOP, 6)
    assert "C3" not in str(moved["fights"][0]["blue"])


def run_moving(events, pid, before, after, minute):
    """minute 부터 pid 의 위치만 바꾼 타임라인."""
    rows = []
    for m in range(16):
        spots = {8: MID, pid: after if m >= minute else before}
        rows.append(
            {
                "timestamp": m * 60_000,
                "participantFrames": {
                    str(i): {"position": spots.get(i, RIVER), "totalGold": 0}
                    for i in range(1, 11)
                },
                "events": [e for e in events if e["timestamp"] // 60_000 == m],
            }
        )
    return review_match(MATCH, {"info": {"frames": rows}})


def test_support_advice_depends_on_place_and_kit():
    def lane(position, kits=None):
        frames = [{"timestamp": m * 60_000, "participantFrames": {
            str(i): {"position": RIVER, "totalGold": 0} for i in range(1, 11)},
            "events": [kill(310_000, 9, 5) | {"position": position}] if m == 5 else []}
            for m in range(16)]  # fmt: skip
        data = review_match(MATCH, {"info": {"frames": frames}}, None, kits)
        return text(data["phases"]["blue"]["lanes"][-1])

    bottom = {"x": 12_800, "y": 2000}
    lock = {"name": "묶기", "cooldown": [10], "description": "적을 속박합니다."}
    assert "바텀을 떠나 탑 라인에서" in lane(TOP)
    assert "원딜보다 앞에 서지" in lane(bottom)
    assert "먼저 들어갈 때는" in lane(bottom, {"C5": read_skills([lock])})


def test_no_next_objective_after_the_game_is_over():
    late = DRAGON | {"timestamp": 900_000}
    row = run([late], minutes=17)["phases"]["red"]["objectives"][0]
    assert row["advice"] == []
    assert "다음 드래곤은 20:00" in str(run([late], minutes=22)["phases"]["red"])

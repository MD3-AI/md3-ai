"""상위 티어 비교: 합계만 저장하고, 충분한 자료에서 크게 벗어난 것만 말한다."""

from chronos.analysis.benchmarks import add_match, compare, empty, landed_rate, load
from chronos.analysis.champion_skills import ROLES
from chronos.analysis.coaching import Coach, read_skills
from chronos.analysis.fights import MatchView, place_of

LANES = ("TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY")


def view(cs=8, back=240_000, wards=5, first=1):
    people = [
        {
            "participantId": i, "teamId": 100 if i < 6 else 200, "championName": f"C{i}",
            "teamPosition": LANES[(i - 1) % 5], "puuid": "비밀계정", "riotIdGameName": "닉네임",
        }
        for i in range(1, 11)
    ]  # fmt: skip
    events = [{"type": "ITEM_PURCHASED", "timestamp": back, "participantId": 1}]
    ward = {"type": "WARD_PLACED", "timestamp": 60_000, "creatorId": 1}
    events += [ward | {"wardType": "SIGHT_WARD"}] * wards + [
        ward | {"wardType": "UNDEFINED"}
    ] * 50
    up = {"type": "SKILL_LEVEL_UP", "participantId": 1, "skillSlot": first}
    events += [up | {"timestamp": t} for t in range(5)]
    events.append(
        {
            "type": "CHAMPION_KILL", "timestamp": 800_000, "killerId": 6, "victimId": 1,
            "victimDamageDealt": [{"participantId": 6, "spellSlot": 0, "magicDamage": 9}],
        }
    )  # fmt: skip
    frames = [
        {
            "timestamp": m * 60_000,
            "participantFrames": {
                str(i): {"minionsKilled": m * cs} for i in range(1, 11)
            },
            "events": events if m == 0 else [],
        }
        for m in range(16)
    ]
    return MatchView({"info": {"participants": people}}, {"info": {"frames": frames}})


def learned(n=30):
    data = empty()
    for i in range(n):
        v = view(cs=7 + i % 3, back=220_000 + i % 3 * 20_000, wards=4 + i % 3)
        add_match(data, v, Coach(v, place_of), "16.9")
    return data


def tips(data, **changes):
    v = view(**changes)
    return " ".join(
        t["when"] for t in compare(data, v, Coach(v, place_of), 1, lambda p, m: None)
    )


def test_only_clear_differences_are_reported():
    data = learned()
    assert tips(data) == ""
    text = tips(data, cs=4, back=600_000, wards=0)
    assert "14분 CS 56" in text and "C1 탑 평균 112 (30명)" in text
    assert "첫 귀환 구매 10:00" in text and "와드 0개" in text
    assert "100%는" in tips(data, first=2)


def test_little_data_says_nothing():
    assert tips(learned(5), cs=1) == "" and tips(None, cs=1) == ""
    assert landed_rate(learned(5), "c1", 0) is None
    assert landed_rate(learned(30), "c1", 0) == (30, 1.0)


def test_saved_data_has_no_people(tmp_path):
    assert "비밀" not in str(learned(1)) and "닉네임" not in str(learned(1))
    broken = tmp_path / "x.json"
    broken.write_text("{", encoding="utf-8")
    assert load(str(broken)) is None and load(None) is None


def test_role_table_fixes_words_that_mislead():
    assert len(ROLES) == 171
    spells = [{"name": "x", "cooldown": [9], "description": "공포 감지 범위 증가"}] * 4
    assert not any(s.hard_cc for s in read_skills(spells, "Khazix"))
    assert [s.hard_cc for s in read_skills(spells, "Ahri")] == [
        False,
        False,
        True,
        False,
    ]
    assert all(s.hard_cc for s in read_skills(spells, "새챔피언"))

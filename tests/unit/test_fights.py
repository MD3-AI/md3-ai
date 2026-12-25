"""합성 타임라인으로 교전 묶기, 판정, 조언, 선수 평가를 확인한다."""

from chronos.analysis.coaching import josa
from chronos.analysis.fights import review_match

MATCH = {
    "info": {
        "participants": [
            {
                "participantId": i,
                "teamId": 100 if i <= 5 else 200,
                "championName": f"C{i}",
                "riotIdGameName": "비밀 닉네임",
            }
            for i in range(1, 11)
        ]
    }
}


def kill(t, killer, victim, helpers=(), hits=(), **extra):
    return {
        "type": "CHAMPION_KILL",
        "timestamp": t,
        "killerId": killer,
        "victimId": victim,
        "assistingParticipantIds": list(helpers),
        "position": {"x": 7000, "y": 7000},
        "bounty": 300,
        "victimDamageReceived": list(hits),
    } | extra


def hit(pid, amount, slot=3, **extra):
    return {
        "participantId": pid, "physicalDamage": amount, "spellSlot": slot,
        "spellName": "x", "basic": False,
    } | extra  # fmt: skip


def review(*events, gold=0):
    frames = [
        {
            "timestamp": 0,
            "participantFrames": {str(i): {"currentGold": gold} for i in range(1, 11)},
            "events": list(events),
        }
    ]
    return review_match(MATCH, {"info": {"frames": frames}})["fights"]


def whens(side):
    return " ".join(a["when"] + a["do"] for a in side["advice"])


def test_verdict_differs_by_side_and_obvious_advice_is_gone():
    hits = [hit(6, 300), hit(7, 100), hit(0, 100, spellName="turretbasicattack")]
    (f,) = review(kill(100_000, 6, 1, [7], hits), gold=2000)
    assert (f["blue"]["grade"], f["blue"]["title"]) == ("bad", "피했어야 할 교전")
    assert f["red"]["title"] == "좋은 교전"
    for word in ("포탑이 나를", "혼자", "인원", "관여"):
        assert word not in str(f["blue"]["advice"]) + str(f["red"]["advice"])


def test_far_or_late_kills_are_other_fights():
    away = {"position": {"x": 1000, "y": 14000}}
    assert len(review(kill(1000, 1, 6), kill(9000, 2, 7))) == 1
    assert len(review(kill(1000, 1, 6), kill(9000, 2, 7, **away))) == 2
    assert len(review(kill(1000, 1, 6), kill(20_000, 2, 7))) == 2


def test_win_without_objective_shows_the_missed_window():
    fight = [kill(1000, 1, 6, [2, 3]), kill(2000, 1, 7, [2, 3])]
    assert "더 쫓지 말고" not in whens(review(*fight[:1])[0]["blue"])
    # 1레벨 부활 10초: 두 번째 처치 직후 첫 상대까지 9초뿐이라 말하지 않는다
    assert "더 쫓지 말고" not in whens(review(*fight)[0]["blue"])
    ups = [{"type": "LEVEL_UP", "timestamp": 0, "participantId": i, "level": 11} for i in (6, 7)]  # fmt: skip
    assert "약 34초" in whens(review(*ups, *fight)[0]["blue"])
    tower = {
        "type": "BUILDING_KILL", "timestamp": 30_000, "teamId": 200,
        "laneType": "MID_LANE", "buildingType": "TOWER_BUILDING",
    }  # fmt: skip
    won = review(*ups, *fight, tower)[0]
    assert "더 쫓지 말고" not in whens(won["blue"])


def test_objective_after_next_fight_is_not_credited():
    dragon = {
        "type": "ELITE_MONSTER_KILL", "timestamp": 50_000,
        "killerTeamId": 200, "monsterType": "DRAGON",
    }  # fmt: skip
    first, second = review(kill(1000, 1, 6), kill(40_000, 2, 7), dragon)
    assert first["blue"]["grade"] == "good" and second["blue"]["grade"] == "even"


def test_no_player_names():
    assert "비밀" not in str(review(kill(1000, 1, 6)))
    assert (
        josa("워윅", "이", "가") == "워윅이"
        and josa("오로라", "이", "가") == "오로라가"
        and josa("초토화 로켓!", "을", "를") == "초토화 로켓!을"
    )


def test_chase_by_the_same_player_is_one_fight():
    near = {"position": {"x": 11_000, "y": 10_000}}  # 약 5,000 떨어진 곳
    assert len(review(kill(1000, 1, 6), kill(9000, 1, 7, **near))) == 1
    assert len(review(kill(1000, 1, 6), kill(9000, 2, 7, **near))) == 2


def test_allies_dying_elsewhere_cancel_the_missed_window():
    ups = [{"type": "LEVEL_UP", "timestamp": 0, "participantId": i, "level": 11} for i in (6, 7)]  # fmt: skip
    won = [kill(1000, 1, 6, [2, 3]), kill(2000, 1, 7, [2, 3])]
    lost = kill(9000, 8, 5, position={"x": 1000, "y": 14_000})
    assert "더 쫓지 말고" not in whens(review(*ups, *won, lost)[0]["blue"])

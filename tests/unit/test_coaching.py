"""스킬 조언: 상대 핵심 스킬, 맞히지 못한 스킬, 이어진 조합, 궁극기가 빠진 시간."""

from chronos.analysis.coaching import read_skills
from chronos.analysis.fights import review_match

BIND = {
    "name": "속박",
    "cooldown": [10],
    "description": "적을 <b>속박</b>하고 피해를 입힙니다.",
}
LEAP = {"name": "도약", "cooldown": [20], "description": "앞으로 도약합니다."}
BLAST = {"name": "폭발", "cooldown": [100], "description": "피해를 입힙니다."}
PLAIN = {"name": "평타", "cooldown": [5], "description": "공격 속도가 증가합니다."}
KIT = read_skills([BIND, LEAP, PLAIN, BLAST])
MATCH = {
    "info": {
        "participants": [
            {
                "participantId": i,
                "teamId": 100 if i <= 5 else 200,
                "championName": f"C{i}",
            }
            for i in range(1, 11)
        ]
    }
}


def hit(pid, slot, n=500):
    return {"participantId": pid, "magicDamage": n, "spellSlot": slot, "basic": False}


def kill(t, killer, victim, received, dealt=(), helpers=()):
    return {
        "type": "CHAMPION_KILL", "timestamp": t, "killerId": killer, "victimId": victim,
        "assistingParticipantIds": list(helpers), "position": {"x": 7000, "y": 7000},
        "victimDamageReceived": received, "victimDamageDealt": list(dealt),
    }  # fmt: skip


def advice(*events, side="blue", haste=0, normal=None):
    ups = [
        {"type": "SKILL_LEVEL_UP", "timestamp": 0, "participantId": i, "skillSlot": s}
        for i in range(1, 11)
        for s in (1, 2, 4)
    ]
    stat = {
        "position": {"x": 7000, "y": 7000},
        "championStats": {"abilityHaste": haste},
    }
    frame = {
        "timestamp": 0,
        "participantFrames": {str(i): stat for i in range(1, 11)},
        "events": [*ups, *events],
    }
    kits = {f"C{i}": KIT for i in range(1, 11)}
    data = review_match(MATCH, {"info": {"frames": [frame]}}, None, kits, normal)
    return [f[side]["advice"] for f in data["fights"]]


def test_enemy_ultimate_gets_a_counter_and_a_window():
    first = kill(60_000, 6, 1, [hit(6, 3)], [hit(6, 0)], [7])
    text = str(advice(first))
    assert "죽기 전에 받은 피해의 100%가 C6의 R 폭발" in text
    assert "C1는 W 도약을 아껴 뒀다가 C6가 R를 쓸 때" in text
    assert "2:30까지 (쿨 약 100초)" in text and "처치는 없었어요" in text
    assert "1:40까지 (쿨 약 50초)" in str(advice(first, haste=100))
    later = kill(100_000, 2, 6, [hit(2, 0)])
    assert "1:40에 이 시간을 써서 C6를 끊었어요" in str(advice(first, later)[0])


def often(slot, rate):
    return {"skills": {"c1": {"death": {slot: [100, rate]}}}}


def test_missing_skill_damage_is_only_something_to_check():
    """기록으로는 안 쓴 것과 빗나간 것을 구분할 수 없어 고치라고 하지 않는다."""
    died, q = kill(60_000, 6, 1, [hit(6, 0)], [hit(6, 3)]), often("Q", 80)
    [found] = [t for t in advice(died, normal=q)[0] if t["kind"] == "check"]
    assert "Q 속박으로 준 피해가 0" in found["when"]
    assert "기록에 없어요" in found["do"] and "%" not in str(found)
    assert found["clips"] == [[50_000, 63_000]]
    landed = kill(60_000, 6, 1, [hit(6, 0)], [hit(6, 0), hit(6, 3)])
    assert "준 피해가 0" not in str(advice(landed, normal=q))
    # 직전 처치에 맞힌 스킬은 쿨타임이므로 탓하지 않는다
    used = kill(55_000, 1, 7, [hit(1, 0)])
    died = kill(60_000, 6, 1, [hit(6, 0)], [hit(6, 3)])
    assert "준 피해가 0" not in str(advice(used, died, normal=q)[0])


def test_ultimate_is_judged_only_with_high_tier_data():
    died = kill(60_000, 6, 1, [hit(6, 0)], [hit(6, 0)])
    assert "준 피해가 0" not in str(advice(died))
    assert "R 폭발로 준 피해가 0" in str(advice(died, normal=often("R", 76)))
    assert "준 피해가 0" not in str(advice(died, normal=often("R", 54)))


def test_repeated_combo_is_counted_once():
    won = [
        kill(t, 2, 6, [hit(2, 3), hit(1, 0, 50)], helpers=[1])
        for t in (60_000, 160_000)
    ]
    first, second = advice(*won)
    assert "2번 통함" in str(first) and "조합" not in str(second)


def test_every_fight_tip_points_at_a_scene():
    first = kill(60_000, 6, 1, [hit(6, 3)], [hit(6, 0)], [7])
    assert all(b - a <= 25_000 for t in advice(first)[0] for a, b in t["clips"])
    assert all(t["clips"] for t in advice(first)[0])


def test_combo_names_an_order_only_when_the_second_skill_follows_a_lock():
    both = kill(60_000, 2, 6, [hit(2, 3), hit(1, 0, 50)], helpers=[1])
    text = str(advice(both))
    assert "C1 Q 속박와 C2 R 폭발" not in text and "한 명에게 같이" in text
    follow = [
        kill(t, 2, 6, [hit(2, 1), hit(1, 0, 50)], helpers=[1])
        for t in (60_000, 160_000)
    ]
    assert "조합" not in str(advice(follow[0]))  # 한 번뿐인 흔한 연계
    text = str(advice(*follow))
    assert "C1 Q 속박이 맞으면 바로 C2 W 도약을 이어" in text
    assert "순서는 기록에 없어요" in text
    alone = kill(60_000, 1, 6, [hit(1, 0), hit(1, 3)])
    assert "조합" not in str(advice(alone))


def test_short_cooldown_skills_are_not_called_precious():
    fast = read_skills([{**BIND, "cooldown": [4]}, LEAP, PLAIN, BLAST])
    assert [s.precious for s in fast] == [False, True, False, True]


def test_skill_of_an_already_dead_ally_is_not_a_combo():
    """피해 목록은 몇 초 전 피해도 담으므로 먼저 죽은 아군의 스킬이 섞인다."""
    lost = kill(55_000, 6, 1, [hit(6, 0)])
    won = kill(60_000, 2, 6, [hit(2, 3), hit(1, 0, 50)], helpers=[1])
    assert "조합" in str(advice(won))
    assert "조합" not in str(advice(lost, won))


def test_dying_one_by_one_to_fewer_enemies():
    fights = [
        kill(t, 6, v, [hit(6, 0)]) for t, v in ((60_000, 1), (68_000, 2), (73_000, 3))
    ]
    text = str(advice(*fights))
    assert "차례로 죽음: 1:00 C1 → 1:08 C2 → 1:13 C3" in text
    together = [kill(60_000 + i * 500, 6, i + 1, [hit(6, 0)]) for i in range(3)]
    assert "차례로 죽음" not in str(advice(*together))


def test_repeated_advice_is_shown_once_with_every_scene():
    died = [kill(t, 6, 1, [hit(6, 0)], [hit(6, 3)]) for t in (60_000, 160_000)]
    rows = advice(*died, normal=often("Q", 80))
    tips = [t for row in rows for t in row if t["kind"] == "check"]
    assert len(tips) == 1 and len(tips[0]["clips"]) == 2
    assert "2번 나옴" in tips[0]["when"]


def test_on_hit_skill_is_not_something_to_dodge(monkeypatch):
    died = kill(60_000, 6, 1, [hit(6, 0)])
    assert "Q를 쓸 때" in str(advice(died))
    monkeypatch.setattr("chronos.analysis.coaching.ON_HIT", {("c6", 0)})
    assert "Q를 쓸 때" not in str(advice(died))


def test_long_range_enemy_never_comes_in(monkeypatch):
    """돌진이 없는 상대에게 "들어오면 쓰세요"라고 하지 않는다."""
    first = kill(60_000, 6, 1, [hit(6, 3)], [hit(6, 0)], [7])
    assert "싸움에 들어오면" in str(advice(first))
    still = {**LEAP, "description": "피해를 입힙니다."}
    monkeypatch.setitem(globals(), "KIT", read_skills([BIND, still, PLAIN, BLAST]))
    assert "싸움에 들어오면" not in str(advice(first))


def test_window_is_dropped_when_the_ultimate_hits_again_inside_it():
    first = kill(60_000, 6, 1, [hit(6, 3)])
    again = kill(100_000, 6, 2, [hit(6, 3)])
    assert "빠진 뒤 2:30까지" not in str(advice(first, again))
    same_cast = kill(70_000, 6, 2, [hit(6, 3)])
    assert "빠진 뒤" in str(advice(first, same_cast))

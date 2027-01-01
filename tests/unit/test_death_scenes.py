"""죽은 장면 복기: 판단 시점 뒤의 일을 근거로 쓰지 않는지와 되풀이된 점을 확인한다."""

import json

from chronos.recording.death_scenes import review_deaths


def kill(t, killer, victim, team="blue", helpers=()):
    who = {"champion": killer, "team": "red"} if killer else None
    return {
        "kind": "event",
        "event_name": "ChampionKill",
        "event_time_ms": t,
        "payload": {
            "killer": who,
            "victim": {"champion": victim, "team": team},
            "assisters": [{"champion": h} for h in helpers],
        },
    }


def hp(t, now):
    return {
        "kind": "self_state",
        "game_time_ms": t,
        "payload": {"current_health": now, "max_health": 1000},
    }


def review(folder, rows, **kw):
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    (folder / "game_events.jsonl").write_text(text, encoding="utf-8")
    return review_deaths(folder, "아리", **kw)


def test_only_what_was_known_before_the_decision_is_used(tmp_path):
    rows = [
        hp(95_000, 400),
        hp(97_000, 50),  # 판단 시점(96초) 뒤의 체력
        kill(90_000, "샤코", "오공"),
        kill(91_000, "아리", "샤코", team="red"),  # 상대가 죽은 것은 세지 않는다
        kill(98_000, "샤코", "럭스"),  # 판단 시점 뒤에 죽은 아군
        kill(100_000, "샤코", "아리", helpers=["멜"]),
    ]
    data = review(tmp_path, rows, map_id=12)
    (death,) = data["deaths"]
    assert (death["ms"], death["decision_ms"], death["hp"]) == (100_000, 96_000, 40)
    assert death["fallen_allies"] == ["오공"] and death["helpers"] == 1
    assert len(death["advice"]) == 2 and "회복 팩" in death["advice"][0]["when"]
    assert data["patterns"] == []
    # 귀환할 수 있는 맵에서는 다른 조건을 적는다
    assert "귀환" in review(tmp_path, rows)["deaths"][0]["advice"][0]["when"]


def test_old_or_missing_health_is_unknown(tmp_path):
    (death,) = review(tmp_path, [hp(10_000, 100), kill(60_000, None, "아리")])["deaths"]
    assert death["hp"] is None and death["killer"] is None and death["advice"] == []


def test_patterns_need_three_repeats(tmp_path):
    rows = []
    for i in range(1, 4):
        rows += [hp(i * 100_000 - 4_500, 200), kill(i * 100_000, "샤코", "아리")]
    texts = [p["text"] for p in review(tmp_path, rows)["patterns"]]
    assert texts == [
        "죽기 4초 전 체력이 이미 50% 이하였던 적이 3번 중 3번입니다.",
        "샤코에게 3번 죽었습니다.",
    ]
    assert review(tmp_path, rows[:4])["patterns"] == []

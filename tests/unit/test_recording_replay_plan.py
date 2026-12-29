"""교전 구간·카메라 계획 시험 (합성 킬 기록만 사용)."""

import pytest

from chronos.recording.replay_plan import (
    KillPoint,
    choose_camera,
    group_by_place,
    plan_clips,
    read_timeline,
)

RED = {6, 7, 8, 9, 10}


def kill(s, x, y, killer, victim, *assists):
    return KillPoint(s * 1000, x, y, killer, victim, assists)


def test_same_time_two_places_become_two_fights():
    fights = group_by_place([
        kill(100, 10_000, 5_000, 8, 1, 7),   # 용 앞
        kill(102, 2_000, 13_000, 2, 6, 3),   # 탑
        kill(108, 10_500, 5_200, 3, 7, 4),   # 다시 용 앞
        kill(140, 10_500, 5_200, 8, 3),      # 같은 곳이지만 한참 뒤
    ])  # fmt: skip
    assert [[k.time_ms // 1000 for k in f.kills] for f in fights] == [
        [100, 108],
        [102],
        [140],
    ]


def test_highlight_reasons():
    solo, multi, dragon = group_by_place(
        [
            kill(100, 1_000, 1_000, 8, 1),
            kill(200, 1_000, 1_000, 8, 1),
            kill(204, 1_000, 1_000, 8, 2),
            kill(300, 10_000, 5_000, 8, 1),
        ],
        [(310_000, 10_200, 5_000, "DRAGON"), (100_000, 10_200, 5_000, "DRAGON")],
    )
    assert solo.highlights == []  # 1:1 솔로킬은 주요 교전이 아님
    assert multi.highlights == ["멀티킬", "3명 참여"]
    assert dragon.highlights == ["용 싸움"]


def test_camera_prefers_teammate_who_survives():
    [f] = group_by_place(
        [kill(100, 0, 0, 1, 6, 2), kill(105, 0, 0, 7, 1, 9), kill(106, 0, 0, 2, 7)]
    )
    assert choose_camera(f, RED) == 9
    [f] = group_by_place([kill(100, 0, 0, 1, 6), kill(105, 0, 0, 2, 7)])
    assert choose_camera(f, RED) == 7  # 모두 죽으면 가장 늦게 죽은 사람
    [f] = group_by_place([kill(100, 0, 0, 0, 1)])
    assert choose_camera(f, RED) is None


def test_plan_modes():
    fights = group_by_place(
        [kill(5, 0, 0, 8, 1, 7), kill(100, 9_000, 0, 7, 2, 9), kill(200, 0, 0, 1, 6)]
    )
    kw = {"me": 8, "team": RED, "game_end_s": 104.0}
    [whole] = plan_clips(fights, mode="self", **kw)
    assert (whole.follow, whole.start_s, whole.end_s) == (8, 0.0, 104.0)
    every = plan_clips(fights, mode="fights", **kw)
    assert [(c.start_s, c.end_s, c.on_own_screen) for c in every] == [
        (0.0, 10.0, True),
        (90.0, 104.0, False),  # 경기 끝을 넘지 않음
    ]
    assert plan_clips(fights, mode="missed", **kw) == every[1:]
    with pytest.raises(ValueError):
        plan_clips(fights, mode="x", **kw)


def test_read_timeline_ignores_other_events():
    pos = {"x": 1, "y": 2}
    kills, objectives = read_timeline([{"events": [
        {"type": "ELITE_MONSTER_KILL", "timestamp": 5, "monsterType": "HORDE", "position": pos},
        {"type": "ELITE_MONSTER_KILL", "timestamp": 6, "monsterType": "DRAGON", "position": pos},
        {"type": "BUILDING_KILL", "timestamp": 7, "position": pos},
        {"type": "CHAMPION_KILL", "timestamp": 8, "killerId": 3, "victimId": 9,
         "assistingParticipantIds": [2], "position": pos},
    ]}, {}])  # fmt: skip
    assert kills == [KillPoint(8, 1.0, 2.0, 3, 9, (2,))]
    assert objectives == [(6, 1.0, 2.0, "DRAGON")]

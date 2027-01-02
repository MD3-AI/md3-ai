"""닉네임 → 챔피언 이름 시험 (합성 그림만 사용)."""

import cv2
import numpy as np

from chronos.recording.nametags import (
    STEP,
    NameTags,
    Tag,
    dead_spans,
    name_tags,
    shape_of,
    tag_box,
)
from chronos.recording.quiet import Patience

H, W = 1080, 1920
NAMES = ("QWXZ", "MMOO", "LITJ")


def unit(x, y, side="them", me=False):
    return {"side": side, "me": me, "x": x / W, "y": y / H, "width": 130 / W, "hp": 1.0}


def draw(units, seed=0):
    """체력바 위 이름 자리에 글자를 적은 화면."""
    frame = np.random.default_rng(seed).integers(20, 60, (H, W, 3), np.uint8)
    for u, text in units:
        x, y, w, h = tag_box(u)
        (tw, _), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
        cv2.putText(frame, text, (x + w // 2 - tw // 2, y + h - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (250, 250, 250), 1, cv2.LINE_AA)  # fmt: skip
    return frame


class Blank:
    def make(self, text, size, **_):
        from chronos.recording.canvas import Sprite

        return Sprite(np.full((10, 30, 3), 255.0, np.float32), np.ones((10, 30), np.float32))  # fmt: skip


def test_dead_time_tells_which_champion():
    def tag(side, seen, me=0):
        return Tag(side, [], seen, me)

    spans = {c: [(i * 100_000, i * 100_000 + 20_000)] for i, c in enumerate("가나다", 1)}  # fmt: skip
    alive = {c: [t for t in range(0, 400_000, 2000) if not spans[c][0][0] <= t <= spans[c][0][1]] for c in "가나다"}  # fmt: skip
    tags = [tag("them", alive["다"]), tag("them", alive["가"]), tag("them", alive["나"])]  # fmt: skip
    name_tags(tags, {"them": "가나다"}, spans, "나")
    assert [t.name for t in tags] == ["다", "가", "나"]
    # 가려낼 기록이 모자라면 정하지 않는다
    unsure = [tag("them", [1000, 2000, 3000, 4000]), tag("them", [1000, 2000, 3000, 5000])]  # fmt: skip
    name_tags(unsure, {"them": "가나다"}, spans, "나")
    assert [t.name for t in unsure] == [None, None]
    mine = [tag("us", [1, 2, 3], me=3)]
    name_tags(mine, {"us": ["나", "라"]}, {}, "나")
    assert mine[0].name == "나"


def test_status_words_are_not_names():
    def shape(text):
        out = np.zeros((28, 176), np.uint8)
        cv2.putText(out, text, (30, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1, 1)
        return out.astype(np.float32)

    seen = list(range(0, 400_000, 2000))
    both = [Tag("us", [shape("STUN")], seen), Tag("them", [shape("STUN")], seen)]
    on_me = Tag("us", [shape("ROOT")], seen, me=len(seen) // 2)
    mine = Tag("us", [shape("MMOO")], [*seen, 1], me=len(seen) + 1)
    spans = {"라": [(100_000, 130_000)]}
    name_tags([*both, on_me, mine], {"us": ["나", "라"], "them": ["가"]}, spans, "나")
    assert [t.name for t in (*both, on_me, mine)] == [None, None, None, "나"]


def test_sudden_camera_moves_are_read_frame_by_frame():
    # 여섯 장 사이 네 번째 화면에서 확 움직인다
    at = [400, 400, 400, 400, 900, 900, 900]
    frames, look = scenes([[(unit(x, 300), "")] for x in at])
    tracks = NameTags(look, Blank()).read(frames)
    for n, x in enumerate(at):
        assert [round(t.at(n)["x"] * W) for t in tracks if t.at(n)].count(x) == 1


def test_respawn_time_comes_from_the_next_record():
    spans = dead_spans([(10_000, "가"), (50_000, "나")], [(12_000, {"가": 6.5}), (60_000, {})])  # fmt: skip
    assert spans == {"가": [(10_000, 18_500)], "나": [(50_000, 53_000)]}


def scenes(rows):
    """[[(unit, 글자), ...], ...] → 화면들과, 그 화면의 체력바를 돌려주는 look."""
    frames = [draw(pairs, n) for n, pairs in enumerate(rows)]
    units = {id(f): [u for u, _ in pairs] for f, pairs in zip(frames, rows, strict=True)}  # fmt: skip
    return frames, lambda f: units[id(f)]


def taught(rows):
    frames, look = scenes(rows)
    tags = NameTags(look, Blank())
    tags.learn((n * 1000, f) for n, f in enumerate(frames))
    return tags


def moving(n):
    spots = ((400, 300), (900, 600), (1400, 500))
    return [(unit(x + 13 * n, y + 7 * n), t) for (x, y), t in zip(spots, NAMES, strict=True)]  # fmt: skip


def test_same_names_group_and_get_covered():
    tags = taught([moving(n) for n in range(6)])
    assert [len(t.seen) for t in tags.tags] == [6, 6, 6]

    u = unit(700, 400)
    frame = draw([(u, NAMES[0])], 9)
    x, y, w, h = tag_box(u)
    assert frame[y : y + h, x : x + w].max() > 200
    outside = frame[y + h + 10 :].copy()
    tags.cover(frame, [{**u, "name": None}])
    assert frame[y : y + h, x : x + w].max() < 100  # 글자가 남지 않는다
    assert (frame[y + h + 10 :] == outside).all()
    tags.cover(frame, [{**u, "name": "가"}])
    assert frame[y : y + h, x : x + w].max() > 200  # 챔피언 이름이 적힌다


def test_a_name_seen_once_holds_for_the_whole_track():
    tags = taught([moving(n) for n in range(6)])
    for tag, name in zip(tags.tags, "가나다", strict=True):
        tag.name = name
    at = [STEP * n for n in range(5)]
    # 가운데 화면에서만 이름이 읽히고, 한 번은 체력바를 놓친다
    rows = [[] for _ in range(at[-1] + 1)]
    for n in (0, 1, 2, 4):
        rows[at[n]] = [(unit(400 + 60 * n, 300), NAMES[0] if n == 2 else "")]
    frames, tags.look = scenes(rows)
    (track,) = tags.read(frames)
    expected = tags.find(shape_of(frames[at[2]], rows[at[2]][0][0], tags.size), "them")[0]  # fmt: skip
    assert expected is not None and track.name == expected.name
    assert [round(track.at(n)["x"] * W) for n in (0, 3, at[3], at[4])] == [400, 430, 580, 640]  # fmt: skip
    assert track.at(at[4] + STEP) is None


def test_one_misread_does_not_put_two_names_on_one_person():
    tags = taught([moving(n) for n in range(6)])
    for tag, name in zip(tags.tags, "가나다", strict=True):
        tag.name = name
    rows = [[] for _ in range(STEP * 4 + 1)]
    for n, text in enumerate((NAMES[0], NAMES[0], NAMES[1], NAMES[0], NAMES[0])):
        rows[n * STEP] = [(unit(400 + 10 * n, 300), text)]
    frames, tags.look = scenes(rows)
    assert len(tags.read(frames)) == 1


def test_one_champion_is_never_shown_twice():
    tags = taught([moving(n) for n in range(6)])
    for tag, name in zip(tags.tags, "가나다", strict=True):
        tag.name = name
    row = [(unit(400, 300), NAMES[0]), (unit(1400, 800), NAMES[0])]
    frames, tags.look = scenes([row])
    names = [t.name for t in tags.read(frames)]
    assert names.count(None) == 1 and len(names) == 2


def test_work_waits_while_a_game_is_on():
    left, said = [True, True, False], []
    rest = Patience(lambda: left.pop(0), say=said.append, every_s=60, nap_s=0)
    rest()
    rest()  # 방금 확인했으므로 다시 묻지 않는다
    assert left == [] and len(said) == 1

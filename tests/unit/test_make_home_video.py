import runpy

import numpy as np

from chronos.paths import ROOT

script = runpy.run_path(str(ROOT / "scripts" / "make_home_video.py"))


def test_only_the_name_above_the_bar_is_blurred():
    rng = np.random.default_rng(0)
    frame = rng.integers(0, 255, (200, 400, 3), np.uint8)
    before = frame.copy()
    x1, y1, x2, y2 = box = script["name_box"]((150, 100, 294, 122), 400, 200)
    assert x1 < 150 and x2 > 294 and y1 < 75 and 100 <= y2 < 106
    script["hide_names"](frame, [box])
    assert frame[y1:y2, x1:x2].std() < before[y1:y2, x1:x2].std() / 4
    frame[y1:y2, x1:x2] = before[y1:y2, x1:x2]
    assert (frame == before).all()


def test_name_box_stays_inside_the_frame():
    assert script["name_box"]((0, 5, 144, 27), 200, 100)[:2] == (0, 0)

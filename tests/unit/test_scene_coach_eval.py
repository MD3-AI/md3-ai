import json

import pytest

from chronos.evaluation.scene_coach import FIXTURE, evaluate

DATA = json.loads(FIXTURE.read_text(encoding="utf8"))


def test_fixture_integrity():
    cases = DATA["cases"]
    assert len({case["id"] for case in cases}) == len(cases) == 15
    assert sum(case["accept"] for case in cases) == 3
    assert evaluate(DATA) == evaluate(DATA)


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda case: case["id"])
def test_scene_advice(case):
    [row] = evaluate({**DATA, "cases": [case]})
    assert row["accepted"] == row["expected"], row

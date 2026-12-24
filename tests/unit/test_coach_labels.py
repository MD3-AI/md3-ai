"""정답표 양식과 채점 (합성 결과만 사용)."""

import importlib.util
import json

import pytest

from chronos.evaluation.coach_labels import (
    LabelSheet,
    SceneLabel,
    blank_sheet,
    check_split,
    compare,
    kappa,
    score,
)
from chronos.paths import ROOT


def _out(sid, ally, enemy, *actions):
    return {
        "scene": {"scene_id": sid, "decision_ms": 1000},
        "decision_video_ms": 2000,
        "features": {
            "features": {"screen_ally_count": ally, "screen_enemy_count": enemy}
        },
        "card": {"message": "비밀 조언", "choices": [{"action": a} for a in actions]},
    }


RESULT = {
    "session_id": "rec_1",
    "scenes": [
        _out("s1", 1, 3, "wait_for_allies", "disengage"),
        _out("s2", 2, 3, "disengage", "keep_distance"),
        _out("s3", None, None),
        _out("s4", 1, 1),
    ],
}


def _label(sid, ally, enemy, hold, good=(), bad=()):
    return SceneLabel(
        scene_id=sid, decision_ms=1000, decision_video_ms=2000, ally_count=ally,
        enemy_count=enemy, should_hold=hold, good_actions=good, bad_actions=bad,
    )  # fmt: skip


def _sheet(*scenes, who="A", split="tune", session="rec_1"):
    return LabelSheet(session_id=session, split=split, annotator=who, scenes=scenes)


def test_blank_sheet_hides_ai_answer():
    text = blank_sheet(RESULT, "tune", "B").model_dump_json()
    assert "비밀" not in text and "disengage" not in text and "screen_" not in text
    assert not any(s.done for s in blank_sheet(RESULT, "tune", "B").scenes)


def test_score_separates_wrong_advice_from_wrong_hold():
    r = score(
        [
            (
                RESULT,
                _sheet(
                    _label("s1", 1, 3, False, ["disengage"], ["wait_for_allies"]),
                    _label("s2", 2, 2, True),
                    _label("s3", 1, 2, False, ["disengage"]),
                    _label("s4", 1, 1, True),
                    _label("gone", 1, 1, True),
                    SceneLabel(scene_id="todo", decision_ms=1, decision_video_ms=None),
                ),
            )
        ]
    )
    assert (r["scored"], r["unlabeled"], r["missing_in_result"]) == (4, 1, 1)
    assert (r["hold_correct"], r["hold_needless"], r["advice_should_hold"]) == (1, 1, 1)
    assert r["hold_rate"] == 0.5 and r["advice_scenes"] == 1
    assert r["first_choice_good"] == 0.0 and r["first_choice_bad"] == 1.0
    assert r["counts"]["enemy_count"] == {
        "exact": 0.667, "answered": 3, "not_measured": 1,
    }  # fmt: skip


def test_empty_score_is_not_zero_percent():
    r = score([(RESULT, blank_sheet(RESULT, "tune", "A"))])
    assert r["scored"] == 0 and r["hold_rate"] is None


@pytest.mark.parametrize(
    "bad",
    [
        {"good_actions": ["disengage"], "bad_actions": ["disengage"]},
        {"should_hold": True, "good_actions": ["disengage"]},
        {"should_hold": False},
        {"ally_count": 1, "unclear": ["ally_count"]},
        {"ally_count": 6},
        {"good_actions": ["attack"]},
    ],
)
def test_contradicting_labels_are_rejected(bad):
    with pytest.raises(ValueError):
        SceneLabel(scene_id="s", decision_ms=1, decision_video_ms=None, **bad)


def test_unclear_count_is_complete_but_not_scored():
    label = SceneLabel(
        scene_id="s1", decision_ms=1, decision_video_ms=1, ally_count=1,
        unclear=["enemy_count"], should_hold=True,
    )  # fmt: skip
    assert label.done
    assert score([(RESULT, _sheet(label))])["counts"]["enemy_count"]["answered"] == 0


def test_compare_two_people():
    a = _sheet(_label("s1", 1, 3, True), _label("s2", 2, 3, False, ["disengage"]))
    b = _sheet(_label("s1", 1, 3, True), _label("s2", 2, 2, True), who="B")
    r = compare(a, b)
    assert r["scenes"] == 2 and r["disagree"] == ["s2"]
    assert r["ally_count_same"] == 1.0 and r["enemy_count_same"] == 0.5
    with pytest.raises(ValueError, match="같은 사람"):
        compare(a, a)


def test_kappa():
    assert kappa([(True, True), (False, False)]) == 1.0
    assert kappa([(True, False), (False, True)]) == -1.0
    assert kappa([(True, True)]) is None and kappa([]) is None


def test_one_match_cannot_be_in_both_splits():
    with pytest.raises(ValueError, match="tune"):
        check_split([_sheet(), _sheet(split="test", who="B")])


def test_script_round_trip(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("sc", ROOT / "scripts/score_coach.py")
    sc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sc)
    result, labels = tmp_path / "r.json", tmp_path / "l.json"
    result.write_text(json.dumps(RESULT), encoding="utf-8")
    args = ["blank", str(result), "--split", "test", "--annotator", "B", "--output", str(labels)]  # fmt: skip
    assert sc.main(args) == 0
    with pytest.raises(SystemExit):
        sc.main(args)
    assert sc.main(["score", "--result", str(result), "--labels", str(labels)]) == 0
    assert json.loads(capsys.readouterr().out)["test"]["unlabeled"] == 4

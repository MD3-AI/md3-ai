"""화면 측정 → 사실 → 모델 답 검사. 실제 모델과 영상 없이 돈다."""

import json

import cv2
import numpy as np
import pytest

from chronos.agents.llm import LLMError
from chronos.agents.scene_analyst import analyze_scene, answer_schema, check_answer
from chronos.features.clip_facts import Snapshot, Unit, build_clip_facts, snapshot
from chronos.schemas import CaptureMode
from chronos.vision.onnx_health_bars import OnnxScreenBarDetector, read_fill
from chronos.vision.yolo_health_bars import ScreenBar

TEAM = CaptureMode.TEAM_FOG_REPLAY


def shot(t, ours, theirs, gap=300, me=False):
    return Snapshot(
        t,
        [Unit(100 + 10 * i, 100, 100, hp, me and i == 0) for i, hp in enumerate(ours)],
        [Unit(100 + gap + 10 * i, 100, 100, hp) for i, hp in enumerate(theirs)],
    )


def facts_of(before, after=(), mode=TEAM):
    return build_clip_facts(
        before,
        after,
        scene_id="s",
        decision_ms=10_000,
        capture_mode=mode,
        detector_name="test",
    )


@pytest.fixture
def fight():
    early = [shot(t, [0.9], [0.8], 800) for t in range(4000, 6000, 500)]
    near = [shot(t, [0.3, 0.6], [0.9, 0.8, 0.7], 200) for t in range(8000, 10001, 500)]
    return early + near


def good(**change):
    return {
        "numbers": "behind",
        "health": "behind",
        "reading": "상대는 3명인데 우리 팀은 2명이라 바로 맞붙으면 부담이 커요.",
        "reading_facts": ["count"],
        "options": [
            {
                "action": "짧게 견제하며 아군을 기다려요",
                "condition": "아군이 오는 중이었다면",
                "cost": "먼저 공격할 기회를 내줘요",
                "facts": ["count"],
            },
            {
                "action": "체력이 낮은 아군을 먼저 빼요",
                "condition": "상대와 거리가 남아 있었다면",
                "cost": "지금 자리를 내줘요",
                "facts": ["weakest"],
            },
        ],
        "check": "아군이 얼마나 가까이 있었나요?",
    } | change


class Fake:
    model = "fake"

    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def generate(self, messages, schema):
        self.seen.append(json.dumps(messages, ensure_ascii=False))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


def test_facts_describe_the_moment(fight):
    f = facts_of(fight)
    text = f.text()
    assert f.hold_reason is None and (f.numbers, f.health) == ("behind", "behind")
    assert "우리 팀 2명, 상대 팀 3명" in text["count"]
    assert "우리 팀 1명, 상대 팀 1명" in text["count_change"]
    assert "우리 팀 약 30%, 상대 팀 약 70%" in text["weakest"]
    assert "좁아졌음" in text["gap"]


def test_later_frames_never_reach_the_model(fight):
    later = [shot(t, [0.1], [0.9] * 5) for t in range(10500, 12001, 500)]
    f = facts_of(fight, later)
    # 이후 화면을 판단 전 목록에 잘못 섞어도 사실은 같다
    assert f.text() == facts_of(fight + later).text()
    assert "상대 팀 5명" in f.outcome[0]
    llm = Fake(good())
    assert analyze_scene(f, llm)[0]
    assert "5명" not in llm.seen[0]


@pytest.mark.parametrize("mode", [CaptureMode.OBSERVER_REPLAY, CaptureMode.UNKNOWN])
def test_unverified_vision_is_measured_but_not_judged(fight, mode):
    f = facts_of(fight, mode=mode)
    llm = Fake()
    assert f.hold_reason and f.text()
    assert analyze_scene(f, llm)[0] is None and not llm.seen


def test_holds_without_enough_to_compare(fight):
    assert facts_of(fight[-2:]).hold_reason
    assert facts_of([shot(t, [0.5], []) for t in range(8000, 10001, 500)]).hold_reason
    assert facts_of(fight, mode=CaptureMode.POV_RECORDING).hold_reason  # 내가 안 보임
    mine = [shot(t, [h], [0.9], me=True) for t, h in
            zip(range(8000, 10001, 500), (0.9, 0.9, 0.4, 0.4, 0.4), strict=True)]  # fmt: skip
    f = facts_of(mine, mode=CaptureMode.POV_RECORDING)
    assert f.hold_reason is None and "약 90%에서 줄었음" in f.text()["my_health"]


@pytest.mark.parametrize(
    "change",
    [
        {"numbers": "ahead"},
        {"reading": "우리 팀은 4명이라서 바로 맞붙으면 부담이 커요. 조심해요."},
        {"reading": "우리 팀은 네 명이라서 바로 맞붙으면 부담이 커요. 조심해요."},
        {"reading": "수적 우위가 있으니 먼저 들어가도 부담이 크지 않아 보여요."},
        {"reading": "상대의 궁극기가 빠진 순간이라 먼저 들어가기 좋아 보여요."},
        {"reading": "물러나면 승률이 올라가니 뒤로 빠지는 편이 좋아 보여요."},
        {"reading_facts": ["made_up"]},
        {"options": [good()["options"][0]] * 2},
        {"extra": 1},
    ],
)
def test_bad_answers_are_rejected(fight, change):
    f = facts_of(fight)
    assert check_answer(json.dumps(good()), f)[1] == []
    assert check_answer(json.dumps(good(**change)), f)[1]


def test_retry_once_then_facts_only(fight):
    f = facts_of(fight)
    answer, trace = analyze_scene(f, Fake("{", good()))
    assert answer and trace["attempts"] == 2 and trace["warning"] is None
    answer, trace = analyze_scene(f, Fake("{", "{", good()))
    assert answer is None and trace["attempts"] == 2
    answer, trace = analyze_scene(f, Fake(LLMError("down")))
    assert answer is None and trace["warning"] == "llm_failed:down"
    assert set(answer_schema(f)["properties"]["reading_facts"]["items"]["enum"]) == set(
        f.text()
    )


def bar_image(color, ratio):
    image = np.full((720, 1280, 3), 20, np.uint8)
    cv2.rectangle(image, (234, 306), (234 + round(104 * ratio) - 1, 313), color, -1)
    return image


@pytest.mark.parametrize("color", [(230, 160, 40), (50, 50, 210), (60, 160, 50)])
def test_read_fill(color):
    box = (200.0, 300.0, 344.0, 322.0)
    assert read_fill(bar_image(color, 0.4), box) == pytest.approx(0.4, abs=0.04)
    assert read_fill(bar_image((20, 20, 20), 1), box) is None
    assert read_fill(bar_image(color, 0.4), (0.0, 300.0, 144.0, 322.0)) is None


def test_replay_color_means_team():
    class Found:
        name = "found"

        def detect(self, image):
            return [
                ScreenBar(side, 0.9, (200.0, y, 344.0, y + 22))
                for side, y in (("ally", 300.0), ("enemy", 400.0), ("enemy", 500.0))
            ]

    image = bar_image((230, 160, 40), 1)
    blue = snapshot(0, image, Found(), TEAM, "blue")
    red = snapshot(0, image, Found(), TEAM, "red")
    live = snapshot(0, image, Found(), CaptureMode.POV_RECORDING, "red")
    assert (
        (len(blue.ours), len(blue.theirs))
        == (1, 2)
        == (len(live.ours), len(live.theirs))
    )
    assert (len(red.ours), len(red.theirs)) == (2, 1)


def test_top_of_screen_is_skipped_only_in_replay():
    class Found:
        name = "found"

        def detect(self, image):
            return [
                ScreenBar("enemy", 0.9, (200.0, y, 344.0, y + 22))
                for y in (13.0, 300.0)
            ]

    image = np.zeros((1080, 1920, 3), np.uint8)
    for mode, seen in (
        (CaptureMode.POV_RECORDING, 2),
        (TEAM, 1),
        (CaptureMode.OBSERVER_REPLAY, 1),
        (CaptureMode.UNKNOWN, 1),
    ):
        assert len(snapshot(0, image, Found(), mode, "blue").theirs) == seen


def test_onnx_output_maps_to_screen():
    class Net:
        def setInput(self, blob):
            assert blob.shape == (1, 3, 736, 1280)

        def forward(self):
            rows = [
                [640, 368, 96, 14, 0, 0.9, 0],
                [641, 368, 96, 14, 0, 0, 0.6],  # 같은 체력바
                [
                    300,
                    20,
                    96,
                    14,
                    0,
                    0,
                    0.9,
                ],  # 화면 맨 위 (거르는 일은 snapshot 이 한다)
                [100, 368, 96, 14, 0, 0, 0.4],  # 기준(0.5)보다 낮은 점수
            ]
            return np.array(rows, np.float32).T[None]

    bars = OnnxScreenBarDetector(None, net=Net()).detect(
        np.zeros((1080, 1920, 3), np.uint8)
    )
    assert sorted(b.side for b in bars) == ["ally", "enemy"]
    (bar,) = (b for b in bars if b.side == "ally")
    assert bar.side == "ally"
    assert bar.box == pytest.approx((888, 529.5, 1032, 550.5), abs=1)

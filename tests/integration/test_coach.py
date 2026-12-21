"""코칭 카드에서 판단 당시 정보와 사후 결과를 분리한다."""

import pytest

from chronos.agents.coach import build_card
from chronos.collectors.fixture import load_fixture
from chronos.paths import FIXTURES, ROOT
from chronos.pipeline.offline import analyze
from chronos.schemas import Visibility
from chronos.vision import FixtureVisionExtractor, load_vision_calibration


@pytest.fixture
def fight():
    match = load_fixture()
    extractor = FixtureVisionExtractor(
        FIXTURES / "fixture_001_vision_sample.json",
        load_vision_calibration(ROOT / "configs/vision/minimap_1080p_default.yaml"),
    )
    vision, features, report, card = analyze(
        match.scenes[0], match.video_artifact, extractor
    )
    return features, report, {ev.evidence_id: ev for ev in vision.evidence}, card


def test_card_does_not_reveal_outcome(fight):
    features, report, lookup, card = fight
    changed = report.model_copy(
        update={
            "observed_outcome": {"label": "미래 결과 노출 금지", "evidence_ids": []}
        }
    )
    assert build_card(changed, features, lookup) == card
    assert "2명" in card.message and "4명" in card.message
    assert [choice.evidence_ids for choice in card.choices] == [["ev_01"], ["ev_01"]]


@pytest.mark.parametrize(
    "change",
    [
        {"visibility": Visibility.OBSERVER_ONLY},
        {"available_at_ms": 1200001},
        {"scene_id": "foreign"},
    ],
)
def test_ineligible_citation_blocks_coaching(fight, change):
    features, report, lookup, _ = fight
    lookup["ev_01"] = lookup["ev_01"].model_copy(update=change)
    with pytest.raises(ValueError):
        build_card(report, features, lookup)


def test_wrong_count_is_not_shown(fight):
    features, report, lookup, _ = fight
    bad = features.model_copy(
        update={"features": {**features.features, "nearby_enemy_count_observed": 99}}
    )
    card = build_card(report, bad, lookup)
    assert card.mode == "hold" and not card.choices
    assert "99" not in card.render()

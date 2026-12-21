"""Unit tests for shared contracts, missingness rules, and E1-E4 decision boundaries."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from chronos.schemas import (
    AlternativeAction,
    CaptureMode,
    ConfidenceLevel,
    ContractValidationError,
    CoordinateSpace,
    EventRecord,
    Evidence,
    EvidenceType,
    FeatureSet,
    Location,
    MatchRecord,
    Scene,
    SceneReport,
    SceneType,
    VerificationStatus,
    VideoArtifact,
    Visibility,
    check_decision_evidence_eligibility,
    partition_evidence_for_decision,
    validate_scene_report_evidence,
)

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"


def _load_json(name: str) -> dict:
    with (FIXTURES_DIR / name).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def test_pydantic_json_roundtrip_and_schema() -> None:
    raw = _load_json("fixture_001_match.json")["match"]
    match = MatchRecord.model_validate_json(json.dumps(raw))
    assert match.to_dict() == raw
    assert MatchRecord.model_validate_json(match.model_dump_json()) == match
    assert "participants" in MatchRecord.model_json_schema()["required"]


def test_nested_participant_id_rejects_numeric_string() -> None:
    raw = _load_json("fixture_001_match.json")["match"]
    raw["participants"][0]["participant_id"] = "1"
    with pytest.raises(ContractValidationError) as error:
        MatchRecord.from_dict(raw)
    assert error.value.errors()[0]["loc"] == ("participants", 0, "participant_id")


def test_report_rejects_string_boolean() -> None:
    data = _report([]).to_dict()
    with pytest.raises(ContractValidationError, match="judgment_held"):
        SceneReport.from_dict({**data, "judgment_held": "false"})


def test_unknown_fields_are_not_silently_dropped() -> None:
    raw = _load_json("fixture_001_match.json")["match"]
    with pytest.raises(ContractValidationError, match="game_duraton_ms"):
        MatchRecord.from_dict({**raw, "game_duraton_ms": 1000})


def test_fixture_match_and_scenes_parse_and_roundtrip() -> None:
    raw = _load_json("fixture_001_match.json")
    match = MatchRecord.from_dict(raw["match"])
    assert match.match_id == "fixture_001"
    assert len(match.participants) == 10
    assert match.to_dict()["match_id"] == "fixture_001"

    video = VideoArtifact.from_dict(raw["video_artifact"])
    assert video.capture_mode == CaptureMode.TEAM_FOG_REPLAY
    assert video.width == 1920 and video.height == 1080

    events = [EventRecord.from_dict(item) for item in raw["events"]]
    assert len(events) == 3

    scenes = [Scene.from_dict(item) for item in raw["scenes"]]
    assert [s.scene_type for s in scenes] == [
        SceneType.FIGHT,
        SceneType.DEATH,
        SceneType.OBJECTIVE,
    ]


def test_mvp_plan_e1_to_e4_boundary_rules() -> None:
    """Verify exact E1-E4 boundary table from docs/MVP_PLAN.md (decision_ms=120000)."""
    vision_raw = _load_json("fixture_001_vision_sample.json")
    review_raw = _load_json("fixture_001_expected_review.json")

    scene_id = "fixture_001_s02_boundary"
    decision_ms = review_raw["scenes"][scene_id]["decision_ms"]
    assert decision_ms == 120000

    evidence_list = [
        Evidence(
            evidence_id=item["evidence_id"],
            match_id="fixture_001",
            scene_id=scene_id,
            type=EvidenceType(item["type"]),
            source=item["source"],
            observed_at_ms=item["observed_at_ms"],
            available_at_ms=item["available_at_ms"],
            visibility=Visibility(item["visibility"]),
            quality=ConfidenceLevel(item["quality"]),
            payload=item["payload"],
            parent_evidence_ids=item.get("parent_evidence_ids", []),
        )
        for item in vision_raw["scenes"][scene_id]["evidence"]
    ]
    by_id = {ev.evidence_id: ev for ev in evidence_list}

    assert check_decision_evidence_eligibility(by_id["E1"], decision_ms) == (True, None)
    assert check_decision_evidence_eligibility(by_id["E2"], decision_ms) == (
        False,
        "available_after_decision",
    )
    assert check_decision_evidence_eligibility(by_id["E3"], decision_ms) == (
        False,
        "disallowed_visibility:observer_only",
    )
    assert check_decision_evidence_eligibility(by_id["E4"], decision_ms) == (
        False,
        "observed_after_decision",
    )

    eligible, rejected = partition_evidence_for_decision(evidence_list, decision_ms)
    assert [ev.evidence_id for ev in eligible] == review_raw["scenes"][scene_id][
        "eligible_decision_evidence_ids"
    ]
    assert sorted(rejected.keys()) == sorted(
        review_raw["scenes"][scene_id]["forbidden_decision_evidence_ids"]
    )


def test_scene_report_verifier_accepts_valid_and_rejects_forbidden_evidence() -> None:
    vision_raw = _load_json("fixture_001_vision_sample.json")
    scene_id = "fixture_001_s02_boundary"
    by_id = {
        item["evidence_id"]: Evidence(
            evidence_id=item["evidence_id"],
            match_id="fixture_001",
            scene_id=scene_id,
            type=EvidenceType(item["type"]),
            source=item["source"],
            observed_at_ms=item["observed_at_ms"],
            available_at_ms=item["available_at_ms"],
            visibility=Visibility(item["visibility"]),
            quality=ConfidenceLevel(item["quality"]),
            payload=item["payload"],
        )
        for item in vision_raw["scenes"][scene_id]["evidence"]
    }

    # Valid held-judgment report: E4 is used ONLY for post-hoc observed_outcome.
    held_report = SceneReport(
        match_id="fixture_001",
        scene_id=scene_id,
        decision_ms=120000,
        whose_action=[2],
        where="river",
        observed_action={"label": "advance", "evidence_ids": ["E1"]},
        observed_outcome={"label": "death", "evidence_ids": ["E4"]},
        alternatives=[],
        limitations=["적 관측 근거 부족으로 교전 인원 비교 보류"],
        verification_status=VerificationStatus.PASSED,
        pipeline_version="0.1.0",
        judgment_held=True,
        hold_reason="insufficient_eligible_enemy_observation",
    )
    assert validate_scene_report_evidence(held_report, by_id) == []

    # Invalid report citing E2 (delayed), E3 (observer_only), E4 (future), and missing ID.
    bad_report = SceneReport(
        match_id="fixture_001",
        scene_id=scene_id,
        decision_ms=120000,
        whose_action=[2],
        where="river",
        observed_action={"label": "advance", "evidence_ids": ["E1"]},
        observed_outcome={"label": "death", "evidence_ids": ["E4"]},
        alternatives=[
            AlternativeAction(
                action="disengage",
                why="invalid citation test",
                expected_effect="none",
                conditions=[],
                tradeoffs=[],
                confidence=ConfidenceLevel.LOW,
                evidence_ids=["E2", "E3", "E4", "E_MISSING"],
            )
        ],
        limitations=[],
        verification_status=VerificationStatus.FAILED,
        pipeline_version="0.1.0",
    )
    violations = validate_scene_report_evidence(bad_report, by_id)
    assert violations == [
        "alternative[0]:E2:available_after_decision",
        "alternative[0]:E3:disallowed_visibility:observer_only",
        "alternative[0]:E4:observed_after_decision",
        "alternative[0]:missing_evidence_id:E_MISSING",
        "report:insufficient_alternatives:1<2_and_not_held",
    ]


def test_feature_set_distinguishes_zero_from_missing_none() -> None:
    # 0 is a valid observed count and does not require a missing_reason.
    fs_zero = FeatureSet(
        scene_id="fixture_001_s01",
        cutoff_ms=1200000,
        features={"nearby_enemy_count_observed": 0, "mean_ally_health_ratio": None},
        availability={"vision": True, "health": False},
        evidence_ids=["ev_01"],
        missing_reasons={"mean_ally_health_ratio": "not_implemented"},
    )
    assert fs_zero.features["nearby_enemy_count_observed"] == 0
    assert fs_zero.features["mean_ally_health_ratio"] is None

    # None without an explicit missing_reason must be rejected.
    with pytest.raises(ContractValidationError, match="missing_reasons"):
        FeatureSet(
            scene_id="fixture_001_s01",
            cutoff_ms=1200000,
            features={"mean_ally_health_ratio": None},
            availability={"health": False},
            evidence_ids=["ev_01"],
            missing_reasons={},
        )


def test_contract_invariants_reject_invalid_inputs() -> None:
    with pytest.raises(ContractValidationError, match="relative_path"):
        VideoArtifact(
            artifact_id="v1",
            match_id="m1",
            relative_path="../outside.mp4",
            sha256="abc",
        )

    with pytest.raises(ContractValidationError, match="relative_path"):
        VideoArtifact(
            artifact_id="v1",
            match_id="m1",
            relative_path="/etc/passwd",
            sha256="abc",
        )

    with pytest.raises(ContractValidationError, match="start_ms <= decision_ms <= end_ms"):
        Scene(
            match_id="m1",
            scene_id="s1",
            scene_type=SceneType.FIGHT,
            start_ms=2000,
            decision_ms=1000,
            end_ms=3000,
            location=None,
            subject_participant_ids=[1],
        )

    with pytest.raises(ContractValidationError, match="available_at_ms"):
        Evidence(
            evidence_id="e1",
            match_id="m1",
            scene_id="s1",
            type=EvidenceType.VISION_OBSERVATION,
            source={},
            observed_at_ms=5000,
            available_at_ms=4999,
            visibility=Visibility.PLAYER_VISIBLE,
            quality=ConfidenceLevel.MEDIUM,
            payload={},
        )

    with pytest.raises(ContractValidationError, match="minimap_normalized"):
        Location(space=CoordinateSpace.MINIMAP_NORMALIZED, x=1.2, y=0.5)

    with pytest.raises(ContractValidationError, match="number"):
        Location(space=CoordinateSpace.SCREEN_PX, x=True, y=10.0)  # type: ignore[arg-type]

    with pytest.raises(ContractValidationError, match="evidence_id"):
        AlternativeAction(
            action="disengage",
            why="no evidence",
            expected_effect="none",
            conditions=[],
            tradeoffs=[],
            confidence=ConfidenceLevel.LOW,
            evidence_ids=[],
        )


def _ev(evidence_id: str, **overrides: object) -> Evidence:
    base: dict[str, object] = {
        "evidence_id": evidence_id,
        "match_id": "fixture_001",
        "scene_id": "s_reg",
        "type": EvidenceType.VISION_OBSERVATION,
        "source": {},
        "observed_at_ms": 100,
        "available_at_ms": 100,
        "visibility": Visibility.TEAM_VISIBLE,
        "quality": ConfidenceLevel.MEDIUM,
        "payload": {},
    }
    base.update(overrides)
    return Evidence(**base)  # type: ignore[arg-type]


def _alt(evidence_ids: list[str], probability: float | None = None) -> AlternativeAction:
    return AlternativeAction(
        action="disengage",
        why="regression",
        expected_effect="none",
        conditions=[],
        tradeoffs=[],
        confidence=ConfidenceLevel.LOW,
        evidence_ids=evidence_ids,
        probability=probability,
    )


def _report(alternatives: list[AlternativeAction], **overrides: object) -> SceneReport:
    base: dict[str, object] = {
        "match_id": "fixture_001",
        "scene_id": "s_reg",
        "decision_ms": 200,
        "whose_action": [1],
        "where": None,
        "observed_action": {"label": "advance", "evidence_ids": []},
        "observed_outcome": {},
        "alternatives": alternatives,
        "limitations": [],
        "verification_status": VerificationStatus.PASSED,
        "pipeline_version": "0.1.0",
    }
    base.update(overrides)
    return SceneReport(**base)  # type: ignore[arg-type]


def test_derived_evidence_inherits_parent_ineligibility() -> None:
    observer_parent = _ev("p_obs", visibility=Visibility.OBSERVER_ONLY)
    future_parent = _ev("p_future", observed_at_ms=300, available_at_ms=300)
    ok_parent = _ev("p_ok")
    lookup = {e.evidence_id: e for e in (observer_parent, future_parent, ok_parent)}

    def derived(eid: str, parents: list[str]) -> Evidence:
        return _ev(eid, type=EvidenceType.DERIVED_FEATURE, parent_evidence_ids=parents)

    assert check_decision_evidence_eligibility(derived("d_ok", ["p_ok"]), 200, lookup) == (
        True,
        None,
    )
    assert check_decision_evidence_eligibility(derived("d1", ["p_obs"]), 200, lookup) == (
        False,
        "parent_ineligible:p_obs:disallowed_visibility:observer_only",
    )
    assert check_decision_evidence_eligibility(derived("d2", ["p_future"]), 200, lookup) == (
        False,
        "parent_ineligible:p_future:observed_after_decision",
    )
    # Grandparent ineligibility propagates through an eligible-looking parent.
    mid = derived("d_mid", ["p_obs"])
    top = derived("d_top", ["d_mid"])
    assert check_decision_evidence_eligibility(top, 200, {**lookup, "d_mid": mid}) == (
        False,
        "parent_ineligible:d_mid:parent_ineligible:p_obs:disallowed_visibility:observer_only",
    )
    # Unresolvable parents are rejected conservatively.
    assert check_decision_evidence_eligibility(derived("d3", ["p_ok"]), 200) == (
        False,
        "parent_lookup_missing",
    )
    assert check_decision_evidence_eligibility(derived("d4", ["nope"]), 200, lookup) == (
        False,
        "missing_parent:nope",
    )
    a = derived("cyc_a", ["cyc_b"])
    b = derived("cyc_b", ["cyc_a"])
    ok, reason = check_decision_evidence_eligibility(a, 200, {"cyc_a": a, "cyc_b": b})
    assert ok is False and reason is not None and "parent_cycle:cyc_a" in reason

    # partition resolves parents from the same list.
    eligible, rejected = partition_evidence_for_decision(
        [observer_parent, ok_parent, derived("d5", ["p_obs"]), derived("d6", ["p_ok"])], 200
    )
    assert [e.evidence_id for e in eligible] == ["p_ok", "d6"]
    assert set(rejected) == {"p_obs", "d5"}


def test_report_validator_rejects_foreign_scope_probability_and_too_few_alternatives() -> None:
    good_a = _ev("g_a")
    good_b = _ev("g_b")
    foreign_match = _ev("f_m", match_id="OTHER")
    foreign_scene = _ev("f_s", scene_id="other_scene")
    lookup = {e.evidence_id: e for e in (good_a, good_b, foreign_match, foreign_scene)}

    valid = _report([_alt(["g_a"]), _alt(["g_b"])])
    assert validate_scene_report_evidence(valid, lookup) == []

    bad = _report(
        [_alt(["f_m"], probability=0.87), _alt(["f_s"])],
        observed_outcome={"label": "death", "evidence_ids": ["f_s"]},
    )
    assert validate_scene_report_evidence(bad, lookup) == [
        "observed_outcome:f_s:foreign_scene:other_scene",
        "alternative[0]:f_m:foreign_match:OTHER",
        "alternative[0]:unverified_probability",
        "alternative[1]:f_s:foreign_scene:other_scene",
    ]

    assert validate_scene_report_evidence(_report([]), lookup) == [
        "report:insufficient_alternatives:0<2_and_not_held"
    ]
    held = _report([], judgment_held=True, hold_reason="insufficient_eligible_evidence")
    assert validate_scene_report_evidence(held, lookup) == []

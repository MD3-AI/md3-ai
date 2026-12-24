"""녹화 장면의 특징: 화면에 보인 인원과 본인 체력. 판단 시점까지의 근거만 쓴다."""

from __future__ import annotations

from collections.abc import Sequence

from chronos.schemas import (
    ConfidenceLevel,
    Evidence,
    EvidenceType,
    FeatureSet,
    Scene,
    Visibility,
    VisionResult,
    check_decision_evidence_eligibility,
)

HEALTH_MAX_AGE_MS = 2_500  # 체력은 약 1초마다 기록된다
HEALTH_DROP_WINDOW_MS = 4_000
SCREEN_FEATURES = ("screen_ally_count", "screen_enemy_count")
HEALTH_FEATURES = ("self_health_ratio", "self_health_drop")

HealthSample = tuple[int, float, float]  # (게임 시각, 현재 체력, 최대 체력)


def health_evidence(scene: Scene, samples: Sequence[HealthSample]) -> list[Evidence]:
    """판단 직전 본인 체력 비율과, 최근 몇 초 사이 최고점에서 줄어든 폭."""
    past = sorted(s for s in samples if s[0] <= scene.decision_ms and s[2] > 0)
    if not past or scene.decision_ms - past[-1][0] > HEALTH_MAX_AGE_MS:
        return []
    at, now, full = past[-1]
    if now <= 0:
        return []
    recent = [hp / m for t, hp, m in past if at - t <= HEALTH_DROP_WINDOW_MS]
    payload = {"self_health_ratio": round(min(1.0, now / full), 3)}
    if len(recent) >= 2:
        payload["self_health_drop"] = round(max(0.0, max(recent) - now / full), 3)
    return [
        Evidence(
            evidence_id=f"{scene.scene_id}:health",
            match_id=scene.match_id,
            scene_id=scene.scene_id,
            type=EvidenceType.API_FRAME,
            source={"api": "live_client_data", "samples": len(recent)},
            observed_at_ms=at,
            available_at_ms=at,
            visibility=Visibility.PLAYER_VISIBLE,
            quality=ConfidenceLevel.HIGH,
            payload=payload,
        )
    ]


def build_session_features(
    scene: Scene, vision: VisionResult, health: Sequence[Evidence]
) -> FeatureSet:
    lookup = {ev.evidence_id: ev for ev in [*vision.evidence, *health]}
    features: dict[str, int | float | None] = {}
    missing: dict[str, str] = {}
    used: list[str] = []
    for name in (*SCREEN_FEATURES, *HEALTH_FEATURES):
        ok = [
            ev
            for ev in lookup.values()
            if name in ev.payload
            and check_decision_evidence_eligibility(ev, scene.decision_ms, lookup)[0]
        ]
        if ok:
            best = max(ok, key=lambda ev: ev.observed_at_ms)
            features[name] = best.payload[name]
            if best.evidence_id not in used:
                used.append(best.evidence_id)
        else:
            features[name] = None
            missing[name] = (
                next(iter(vision.warnings), "not_observed")
                if name in SCREEN_FEATURES
                else "health_not_recorded"
            )
    return FeatureSet(
        scene_id=scene.scene_id,
        cutoff_ms=scene.decision_ms,
        features=features,
        availability={
            "vision": features["screen_enemy_count"] is not None,
            "health": features["self_health_ratio"] is not None,
            "timeline": False,
            "visibility_verified": bool(used),
        },
        evidence_ids=used,
        missing_reasons=missing,
    )

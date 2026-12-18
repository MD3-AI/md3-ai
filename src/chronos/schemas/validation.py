"""근거(Evidence) 검사 규칙. A와 B가 같이 쓰는 공통 코드.

이 파일이 하는 일을 한 줄로 말하면:
  "대안 행동을 제안할 때, 그 순간 플레이어가 실제로 알 수 있었던 정보만 쓰게 막는다."

왜 필요한가:
  우리는 이미 끝난 경기를 분석한다. 그래서 결과(누가 죽었는지)도 알고,
  관전 화면으로 적 위치도 다 볼 수 있다. 이걸 그대로 쓰면
  "적 4명이 숨어 있었으니 물러났어야지" 같은, 당시에는 알 수 없던 정보로
  플레이어를 평가하는 불공정한 코칭이 된다. 이 파일이 그걸 걸러낸다.

설계서 5.1절, MVP_PLAN.md의 E1~E4 경계 테스트를 코드로 옮긴 것이다.
"""

from __future__ import annotations

from collections.abc import Mapping

from chronos.schemas.contracts import (
    CaptureMode,
    Evidence,
    SceneReport,
    Visibility,
)

# 대안 판단 근거로 쓸 수 있는 시야 등급.
#   player_visible: 그 플레이어 화면에 보였음
#   team_visible:   팀 시야(미니맵)에 보였음
# 반대로 observer_only(관전자만 봄), unknown(확인 불가)은 근거로 못 쓴다.
ALLOWED_DECISION_VISIBILITIES: frozenset[Visibility] = frozenset(
    {Visibility.PLAYER_VISIBLE, Visibility.TEAM_VISIBLE}
)

# 판단 보류가 아니라면 대안을 최소 몇 개 내야 하는지 (설계서 1.1, 인수 기준 M06).
MIN_ALTERNATIVES_WHEN_NOT_HELD = 2


def default_visibility_for_capture_mode(
    capture_mode: CaptureMode,
    *,
    is_enemy: bool,
) -> Visibility:
    """영상을 어떻게 녹화했는지(capture_mode)를 보고 미니맵 탐지 결과의 기본 시야 등급을 정한다.

    탐지기가 아이콘 하나를 찾았을 때 "이걸 플레이어가 볼 수 있었나?"를 정하는 함수.
    """
    if capture_mode == CaptureMode.POV_RECORDING:
        # 플레이어 본인 화면을 녹화한 영상.
        # 지금 탐지기는 "미니맵"만 본다. 미니맵에는 플레이어 본인이 아니라
        # 팀 전체 시야(아군 와드, 아군 챔피언 주변)가 표시되므로 "팀이 봤음"이 맞다.
        # 나중에 미니맵이 아닌 본 화면에서 탐지하면 그건 player_visible로 따로 다룬다.
        return Visibility.TEAM_VISIBLE
    if capture_mode == CaptureMode.TEAM_FOG_REPLAY:
        # 리플레이를 "한 팀 시야"로 녹화한 영상: 보이는 건 그 팀이 본 것.
        return Visibility.TEAM_VISIBLE
    if capture_mode == CaptureMode.OBSERVER_REPLAY:
        # 관전 모드 영상: 전장의 안개 없이 10명이 다 보인다.
        # 적이 보였다고 해서 플레이어도 봤다는 보장이 없으므로 "관전자만 봄".
        return Visibility.OBSERVER_ONLY if is_enemy else Visibility.UNKNOWN
    # 녹화 방식을 모르면 판단할 수 없다.
    return Visibility.UNKNOWN


def cap_vision_evidence_visibility(
    declared: Visibility,
    capture_mode: CaptureMode,
) -> Visibility:
    """영상에서 나온 근거의 시야 등급을, 녹화 방식이 보장할 수 있는 만큼으로 낮춘다.

    예) fixture나 탐지기가 "팀이 봤음(team_visible)"이라고 적어 놨더라도
        영상이 관전 모드라면 그 말을 믿을 수 없다 → "관전자만 봄"으로 강제로 내린다.

    주의: 근거 하나에 "아군 2명, 적 4명"처럼 아군·적 정보가 같이 묶여 있어서
          관전 모드에서는 근거 전체를 내린다. 아군 정보도 같이 빠지는 보수적 규칙이다.
    """
    if capture_mode == CaptureMode.OBSERVER_REPLAY:
        return Visibility.OBSERVER_ONLY
    if capture_mode == CaptureMode.UNKNOWN:
        return Visibility.UNKNOWN
    # 플레이어 화면 / 팀 시야 리플레이 / 합성 데이터는 적힌 값을 그대로 쓴다.
    return declared


def _check_own_rules(evidence: Evidence, decision_ms: int) -> str | None:
    """근거 자기 자신만 보고 검사한다. 통과하면 None, 실패하면 이유 문자열을 돌려준다."""
    # 규칙 1: 판단 시점 이후에 일어난 일은 못 쓴다. (미래 정보 금지)
    if evidence.observed_at_ms > decision_ms:
        return "observed_after_decision"
    # 규칙 2: 일어난 건 판단 전이어도, 플레이어가 알게 된 게 판단 후면 못 쓴다.
    #        (예: 119.9초에 일어났지만 120.001초에야 화면에 뜬 정보)
    if evidence.available_at_ms > decision_ms:
        return "available_after_decision"
    # 규칙 3: 플레이어나 팀이 볼 수 없었던 정보는 못 쓴다.
    if evidence.visibility not in ALLOWED_DECISION_VISIBILITIES:
        return f"disallowed_visibility:{evidence.visibility.value}"
    return None


def check_decision_evidence_eligibility(
    evidence: Evidence,
    decision_ms: int,
    evidence_by_id: Mapping[str, Evidence] | None = None,
) -> tuple[bool, str | None]:
    """이 근거를 "대안 행동 제안"의 이유로 써도 되는지 검사한다.

    돌려주는 값: (써도 되면 True, 안 되면 False, 안 되는 이유)

    규칙 1~3은 _check_own_rules 참고. 여기에 규칙 4가 추가된다.

    규칙 4 (계산된 근거는 원재료까지 검사):
      어떤 근거는 다른 근거로부터 계산해서 만든다.
        예) 원재료: "아군 2명, 적 4명 보임"  (관측 기록)
            계산값: "수적 열세 2명"          (원재료로 계산한 값)
      계산값은 parent_evidence_ids에 원재료 ID를 적어 둔다.
      원재료가 못 쓰는 정보(예: 관전자만 본 적 위치)라면, 그걸로 계산한 값도 못 쓴다.
      계산값에 "팀이 봤음"이라고 붙어 있어도 믿지 않고 원재료까지 거슬러 올라가 확인한다.

    evidence_by_id: 원재료 근거를 ID로 찾기 위한 표. 없으면 원재료를 확인할 수 없으니 거부한다.
    """
    return _check_recursive(evidence, decision_ms, evidence_by_id, visiting=frozenset())


def _check_recursive(
    evidence: Evidence,
    decision_ms: int,
    evidence_by_id: Mapping[str, Evidence] | None,
    visiting: frozenset[str],
) -> tuple[bool, str | None]:
    """근거 → 원재료 → 원재료의 원재료 … 순서로 끝까지 따라가며 검사한다.

    visiting: 지금 따라가는 중인 근거 ID들. A의 원재료가 B이고 B의 원재료가 A인
              잘못된 데이터(순환)에서 무한 반복에 빠지지 않게 막는다.
    """
    # 먼저 자기 자신 검사 (시간, 시야)
    reason = _check_own_rules(evidence, decision_ms)
    if reason is not None:
        return False, reason

    # 원재료가 없는 근거(직접 관측한 기록)는 여기서 통과.
    if not evidence.parent_evidence_ids:
        return True, None

    # 원재료가 있는데 찾을 표가 없으면 확인 불가 → 안전하게 거부.
    if evidence_by_id is None:
        return False, "parent_lookup_missing"

    visiting = visiting | {evidence.evidence_id}
    for parent_id in evidence.parent_evidence_ids:
        # 이미 따라온 근거가 다시 나오면 순환 데이터 → 거부.
        if parent_id in visiting:
            return False, f"parent_cycle:{parent_id}"
        parent = evidence_by_id.get(parent_id)
        # 원재료 ID가 표에 없으면 출처를 확인할 수 없음 → 거부.
        if parent is None:
            return False, f"missing_parent:{parent_id}"
        # 원재료도 같은 규칙으로 검사. 하나라도 실패하면 이 근거도 실패.
        ok, parent_reason = _check_recursive(parent, decision_ms, evidence_by_id, visiting)
        if not ok:
            return False, f"parent_ineligible:{parent_id}:{parent_reason}"
    return True, None


def partition_evidence_for_decision(
    evidence_items: list[Evidence],
    decision_ms: int,
    extra_evidence_by_id: Mapping[str, Evidence] | None = None,
) -> tuple[list[Evidence], dict[str, str]]:
    """근거 목록을 "대안 판단에 써도 되는 것"과 "안 되는 것(+이유)"으로 나눈다.

    원재료는 같은 목록 안에서 찾고, 목록 밖에 있는 원재료는 extra_evidence_by_id로 넘긴다.
    """
    # 원재료를 찾을 표 만들기: 목록 밖 근거 + 목록 안 근거
    lookup: dict[str, Evidence] = dict(extra_evidence_by_id or {})
    lookup.update({item.evidence_id: item for item in evidence_items})

    eligible: list[Evidence] = []
    rejected: dict[str, str] = {}
    for item in evidence_items:
        ok, reason = check_decision_evidence_eligibility(item, decision_ms, lookup)
        if ok:
            eligible.append(item)
        else:
            rejected[item.evidence_id] = reason or "ineligible"
    return eligible, rejected


# ──[합의 필요 #2-2] 다른 장면의 근거를 인용 못 하게 막는 규칙을 유지할지 ──────────
# 무엇을 정하나: 리포트가 "같은 경기·같은 장면"의 근거만 인용하게 할지
# 지금 상태:     엄격하게 막아 둠. 다른 장면 근거를 인용하면 위반.
# 고민되는 점:   나중에 "5분 전부터 골드가 계속 밀렸다"처럼 앞 장면이나 경기 전체 근거가
#                필요해질 수 있다. 그때 이 규칙이 걸린다.
# 선택지:        A) 지금은 엄격하게 두고, 필요해지면 그때 완화 (동경 제안)
#                B) 처음부터 "같은 경기면 허용"으로 완화
# 종수님 쪽 영향: DB evidence 테이블이 장면 단위(scene_id)로 묶이는 설계와 연결됨
# 정하면 바꿀 곳: 아래 함수
# ─────────────────────────────────────────────────────────────────────
def _scope_violation(report: SceneReport, evidence: Evidence) -> str | None:
    """근거가 이 리포트와 같은 경기·같은 장면 것인지 확인한다. 다르면 이유를 돌려준다."""
    if evidence.match_id != report.match_id:
        return f"foreign_match:{evidence.match_id}"
    if evidence.scene_id != report.scene_id:
        return f"foreign_scene:{evidence.scene_id}"
    return None


def validate_scene_report_evidence(
    report: SceneReport,
    evidence_by_id: Mapping[str, Evidence],
) -> list[str]:
    """완성된 장면 리포트(LLM이나 템플릿이 만든 것)가 규칙을 지키는지 최종 검사한다.

    돌려주는 값: 위반 목록. 빈 목록이면 통과.

    검사 항목:
      1. 리포트가 인용한 근거 ID가 실제로 존재하는가 (LLM이 지어낸 ID 차단)
      2. 그 근거가 이 경기·이 장면 것인가 (다른 경기 근거를 끌어오는 것 차단)
      3. 대안의 이유로 쓴 근거가 위 규칙 1~4를 통과하는가 (미래·관전자 정보 차단)
      4. 대안에 확률(%)을 붙이지 않았는가 (검증 안 된 숫자 금지, 설계서 5.1 / 8.1)
      5. 판단 보류가 아니면 대안을 2개 이상 냈는가 (설계서 1.1, M06)

    참고: 실제 행동/결과(observed_action/outcome)는 사후 설명이라 미래 정보여도 괜찮다.
          그래서 2번(존재·소속)만 검사하고 시간·시야 규칙은 대안에만 적용한다.
    """
    violations: list[str] = []

    # 실제 행동 / 실제 결과 부분: 근거가 존재하고 이 장면 것인지만 본다.
    for section_name, section in (
        ("observed_action", report.observed_action),
        ("observed_outcome", report.observed_outcome),
    ):
        for ev_id in section.get("evidence_ids", []):
            ev = evidence_by_id.get(ev_id)
            if ev is None:
                violations.append(f"{section_name}:missing_evidence_id:{ev_id}")
                continue
            scope = _scope_violation(report, ev)
            if scope is not None:
                violations.append(f"{section_name}:{ev_id}:{scope}")

    # 대안 부분: 존재·소속 + 시간·시야 규칙 + 확률 금지까지 전부 본다.
    for idx, alt in enumerate(report.alternatives):
        for ev_id in alt.evidence_ids:
            ev = evidence_by_id.get(ev_id)
            if ev is None:
                violations.append(f"alternative[{idx}]:missing_evidence_id:{ev_id}")
                continue
            scope = _scope_violation(report, ev)
            if scope is not None:
                violations.append(f"alternative[{idx}]:{ev_id}:{scope}")
                continue
            ok, reason = check_decision_evidence_eligibility(
                ev, report.decision_ms, evidence_by_id
            )
            if not ok:
                violations.append(f"alternative[{idx}]:{ev_id}:{reason}")
        if alt.probability is not None:
            violations.append(f"alternative[{idx}]:unverified_probability")

    # 판단을 보류하지 않았다면 대안이 최소 2개는 있어야 한다.
    if not report.judgment_held and len(report.alternatives) < MIN_ALTERNATIVES_WHEN_NOT_HELD:
        violations.append(
            f"report:insufficient_alternatives:{len(report.alternatives)}"
            f"<{MIN_ALTERNATIVES_WHEN_NOT_HELD}_and_not_held"
        )

    return violations

"""장면 리포트의 사람 검수. 원본 리포트는 바꾸지 않고 검수 이력만 덧붙인다."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from chronos.feedback.provenance import describe_run
from chronos.schemas import (
    Evidence,
    SceneReport,
    check_decision_evidence_eligibility,
    validate_scene_report_evidence,
)
from chronos.storage.database import (
    evidence,
    feedback_revisions,
    feedback_selection,
    matches,
    reports,
    runs,
)

SCHEMA_VERSION = "1.0"
Status = Literal["pending", "approved", "corrected", "rejected", "deferred"]
Tag = Literal[
    "factual_error",
    "missing_evidence",
    "wrong_timestamp",
    "hidden_information",
    "future_leakage",
    "impossible_action",
    "generic_advice",
    "overconfidence",
    "incomplete_alternative",
    "correct_abstention",
    "other",
]
# 검수자가 고칠 수 있는 칸. 나머지는 원본과 같아야 한다
EDITABLE = {"alternatives", "limitations", "judgment_held", "hold_reason"}


class FeedbackInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Status
    expected_revision: int = Field(ge=0)  # 처음이면 0
    reviewer_id: str = Field(pattern=r"^[a-z0-9_]{1,30}$")
    reason: str = Field(default="", max_length=2000)
    error_tags: list[Tag] = Field(default_factory=list, max_length=11)
    corrected_report: dict[str, Any] | None = None
    training_opt_in: bool = False


class Conflict(RuntimeError):
    """다른 화면에서 먼저 저장했다."""


class Rejected(ValueError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(", ".join(problems))


def report_hash(scene: Mapping[str, Any]) -> str:
    text = json.dumps(scene, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def load_scene(db, run_id: str, scene_id: str):
    """(리포트 전체, 원본 장면, 이 장면의 근거). 없으면 LookupError."""
    report = db.scalar(select(reports.c.data).where(reports.c.run_id == run_id))
    if not report:
        raise LookupError("완료된 분석이 없습니다.")
    raw = next((s for s in report["scenes"] if s["scene_id"] == scene_id), None)
    if raw is None:
        raise LookupError("이 분석에 없는 장면입니다.")
    lookup: dict[str, Evidence] = {}
    for row in db.scalars(select(evidence.c.data).where(evidence.c.run_id == run_id)):
        if row["scene_id"] != scene_id or row["match_id"] != raw["match_id"]:
            continue
        ev = Evidence.model_validate(row)
        if ev.evidence_id in lookup:
            raise ValueError("근거 ID가 중복되었습니다.")
        lookup[ev.evidence_id] = ev
    return report, raw, lookup


def check_report(
    candidate: Mapping[str, Any],
    original: Mapping[str, Any],
    lookup: Mapping[str, Evidence],
) -> list[str]:
    """기존 SceneReport 계약과 근거 규칙으로 검사한다. 빈 목록이면 통과."""
    try:
        report = SceneReport.model_validate(candidate)
    except ValidationError as exc:
        return [
            "schema:" + ".".join(map(str, e["loc"])) + ":" + e["type"]
            for e in exc.errors()
        ]
    data = report.to_dict()
    problems = [
        f"locked_field:{k}"
        for k in original
        if k not in EDITABLE and data.get(k) != original[k]
    ]
    if report.judgment_held and report.alternatives:
        problems.append("report:held_with_alternatives")
    if not report.judgment_held and report.hold_reason:
        problems.append("report:hold_reason_without_hold")
    return problems + validate_scene_report_evidence(report, lookup)


def check_input(body: FeedbackInput, original, lookup) -> list[str]:
    """확정하려면 비어 있어야 하는 문제 목록. 초안(pending)은 문제가 있어도 저장한다."""
    problems = []
    fixed = body.corrected_report
    if body.status in {"corrected", "rejected", "deferred"} and not body.reason:
        problems.append("reason:required")
    if body.status == "rejected" and not body.error_tags:
        problems.append("error_tags:required")
    if body.status == "approved" and set(body.error_tags) - {"correct_abstention"}:
        problems.append("error_tags:not_allowed_when_approved")
    held = original["judgment_held"]
    if "correct_abstention" in body.error_tags and not held:
        problems.append("error_tags:not_an_abstention")
    if body.status == "corrected" and fixed is None:
        problems.append("corrected_report:required")
    if fixed is not None:
        if body.status not in {"corrected", "pending"}:
            problems.append("corrected_report:not_allowed")
        found = check_report(fixed, original, lookup)
        problems += found
        if not found and SceneReport.model_validate(fixed).to_dict() == original:
            problems.append("corrected_report:unchanged")
    elif body.status == "approved":
        problems += check_report(original, original, lookup)
    return problems


def eligibility(row: Mapping[str, Any], report: Mapping[str, Any]) -> list[str]:
    """학습에 쓸 수 없는 까닭. 권한 기록과 최종 승인은 P2 전이라 항상 막힌다."""
    reasons = []
    if row["status"] == "deferred":
        reasons.append("needs_separate_approval")
    elif row["status"] not in {"approved", "corrected"}:
        reasons.append("not_a_learning_target")
    if row["validation_status"] != "passed":
        reasons.append("validation_failed")
    if not row["training_opt_in"]:
        reasons.append("not_opted_in")
    reasons.append(
        "fixture_only" if report["is_synthetic_validation"] else "permission_unverified"
    )
    return [*reasons, "final_approval_missing"]


def _public(row, report, latest: int, active: int | None) -> dict[str, Any]:
    reasons = eligibility(row.data, report)
    return {
        "feedback_id": row.feedback_id,
        "revision": row.revision,
        **row.data,
        "is_latest": row.revision == latest,
        "is_active": row.revision == active,
        "superseded": row.revision != latest,
        "training_eligible": not reasons,
        "eligibility_reasons": reasons,
    }


def _selection(db, run_id: str, scene_id: str):
    t = feedback_selection
    return db.execute(
        select(t).where(t.c.run_id == run_id, t.c.scene_id == scene_id)
    ).first()


def history(engine, run_id: str, scene_id: str) -> dict[str, Any]:
    with engine.connect() as db:
        report, original, lookup = load_scene(db, run_id, scene_id)
        state = db.scalar(select(runs.c.data).where(runs.c.run_id == run_id))
        chosen = _selection(db, run_id, scene_id)
        rows = []
        if chosen:
            t = feedback_revisions
            rows = db.execute(
                select(t)
                .where(t.c.feedback_id == chosen.feedback_id)
                .order_by(t.c.revision.desc())
            ).all()
    items = []
    for ev in lookup.values():
        ok, why = check_decision_evidence_eligibility(
            ev, original["decision_ms"], lookup
        )
        items.append(
            {
                "id": ev.evidence_id,
                "source": ev.type.value,
                "observed_ms": ev.observed_at_ms,
                "available_ms": ev.available_at_ms,
                "visibility": ev.visibility.value,
                "usable": ok,
                "blocked_by": why,
            }
        )
    made = {p.scene_id: p for p in describe_run(state, report)}.get(scene_id)
    version = chosen.version if chosen else 0
    active = chosen.active_revision if chosen else None
    return {
        "run_id": run_id,
        "report_id": report["report_id"],
        "scene_id": scene_id,
        "original": original,
        "original_report_hash": report_hash(original),
        "provenance": made.model_dump() if made else None,
        "evidence": sorted(items, key=lambda i: (i["observed_ms"], i["id"])),
        "latest_revision": version,
        "active_revision": active,
        "revisions": [_public(r, report, version, active) for r in rows],
    }


def save(engine, run_id: str, scene_id: str, body: FeedbackInput) -> dict[str, Any]:
    """검수 하나를 덧붙인다. 이력과 최신 번호는 한 트랜잭션으로 저장한다."""
    try:
        with engine.begin() as db:
            report, original, lookup = load_scene(db, run_id, scene_id)
            chosen = _selection(db, run_id, scene_id)
            if (chosen.version if chosen else 0) != body.expected_revision:
                raise Conflict
            problems = check_input(body, original, lookup)
            draft = body.status == "pending"
            if problems and not draft:
                raise Rejected(problems)
            revision = body.expected_revision + 1
            active = (
                revision if not draft else chosen.active_revision if chosen else None
            )
            t = feedback_selection
            if chosen:
                fid = chosen.feedback_id
                changed = db.execute(
                    t.update()
                    .where(
                        t.c.run_id == run_id,
                        t.c.scene_id == scene_id,
                        t.c.version == body.expected_revision,
                    )
                    .values(version=revision, active_revision=active)
                )
                if changed.rowcount != 1:
                    raise Conflict
            else:
                fid = str(uuid4())
                db.execute(
                    t.insert().values(
                        run_id=run_id,
                        scene_id=scene_id,
                        feedback_id=fid,
                        version=revision,
                        active_revision=active,
                    )
                )
            data = body.model_dump(exclude={"expected_revision"})
            data["error_tags"] = list(dict.fromkeys(body.error_tags))
            data |= {
                "schema_version": SCHEMA_VERSION,
                "report_id": report["report_id"],
                "match_id": original["match_id"],
                "decision_ms": original["decision_ms"],
                "original_report_hash": report_hash(original),
                "validation_status": "failed" if problems else "passed",
                "validation_errors": problems,
                "created_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
            }
            db.execute(
                feedback_revisions.insert().values(
                    feedback_id=fid,
                    revision=revision,
                    run_id=run_id,
                    scene_id=scene_id,
                    data=data,
                )
            )
    except IntegrityError as exc:  # 두 화면이 동시에 첫 검수를 저장했다
        raise Conflict from exc
    return history(engine, run_id, scene_id)


def queue(engine) -> list[dict[str, Any]]:
    """모든 리포트의 장면과 최신 검수. 검수 전이면 pending, 0번이다."""
    out = []
    with engine.connect() as db:
        latest = {
            (r.run_id, r.scene_id): r
            for r in db.execute(
                select(feedback_revisions).join(
                    feedback_selection,
                    (
                        feedback_revisions.c.feedback_id
                        == feedback_selection.c.feedback_id
                    )
                    & (feedback_revisions.c.revision == feedback_selection.c.version),
                )
            )
        }
        rows = db.execute(
            select(
                runs.c.run_id,
                runs.c.data.label("state"),
                reports.c.data.label("report"),
                matches.c.data.label("match"),
            )
            .join(reports, reports.c.run_id == runs.c.run_id)
            .join(matches, matches.c.match_id == runs.c.match_id)
        ).all()
    for r in rows:
        kinds = {s["scene_id"]: s["scene_type"] for s in r.match["scenes"]}
        made = {p.scene_id: p for p in describe_run(r.state, r.report)}
        for scene in r.report["scenes"]:
            sid = scene["scene_id"]
            found = latest.get((r.run_id, sid))
            data = found.data if found else {}
            p = made.get(sid)
            out.append(
                {
                    "run_id": r.run_id,
                    "report_id": r.report["report_id"],
                    "scene_id": sid,
                    "match_id": scene["match_id"],
                    "decision_ms": scene["decision_ms"],
                    "scene_type": kinds.get(sid),
                    "patch": r.match["match"].get("patch"),
                    "analyzed_at": r.state.get("created_at"),
                    "judgment_held": scene["judgment_held"],
                    "output_source": p.output_source if p else None,
                    "model": p.model if p else None,
                    "status": data.get("status", "pending"),
                    "revision": found.revision if found else 0,
                    "error_tags": data.get("error_tags", []),
                    "reviewer_id": data.get("reviewer_id"),
                    "reviewed_at": data.get("created_at"),
                }
            )
    out.sort(key=lambda i: (i["analyzed_at"] or "", -i["decision_ms"]), reverse=True)
    return out

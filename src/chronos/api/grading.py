"""조언 채점 화면의 API. 채점은 이 PC의 SQLite에만 저장한다."""

import json
import re
from collections import defaultdict
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert

from chronos.agents.scene_questions import ask
from chronos.api.ai_coach import saved_advice
from chronos.api.match_review import footage, load_review
from chronos.api.principles import all_principles
from chronos.api.recording_questions import recording_items
from chronos.api.video import local_only
from chronos.evaluation.grading import flatten, summarize
from chronos.paths import ROOT, artifact_root
from chronos.storage.database import advice_grades as table
from chronos.storage.database import ai_advice

PICKS = ROOT / "data/grading_matches.json"
router = APIRouter(prefix="/grading", dependencies=[Depends(local_only)])


class Interview(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=180)
    answer: str = Field(min_length=1, max_length=1000)
    source: str = Field(min_length=1, max_length=150)


Category = Literal[
    "lane", "fight", "position", "skill", "vision", "objective", "macro", "recall"
]
Explanation = Annotated[str, Field(max_length=600)]


class ActionRating(BaseModel):
    """실제 행동 평가. 점수 미입력은 항목 자체를 생략하고 N/A는 별도 집계한다."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    score: Annotated[StrictInt, Field(ge=1, le=5)] | Literal["N/A"]
    confidence: Literal["high", "medium", "low", "unknown"] = "unknown"
    action: Explanation = ""
    risk: Explanation = ""
    benefit: Explanation = ""
    response: Explanation = ""
    alternative: Explanation = ""
    rationale: Explanation = ""
    missing: Explanation = ""


class Grade(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    interview: Interview | None = None
    rubric: dict[Category, ActionRating] = Field(default_factory=dict)
    verdict: Literal["good", "unsure", "bad", "unseen"] | None = None
    reasons: list[Literal["fact", "context", "obvious", "wording"]] = Field(
        default_factory=list, max_length=4
    )
    edited: str = Field(default="", max_length=1000)
    note: str = Field(default="", max_length=1000)
    # "AI로 분석하기"를 누르면 이 PC의 로컬 모델이 읽는다
    lesson: str = Field(default="", max_length=2000)


def items_of(mid: str, request: Request):
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        raise HTTPException(422, "한국 서버 경기 번호(KR_숫자)를 입력하세요.")
    review = load_review(mid)
    items = saved_advice(request, mid) + flatten(review)
    champions = {name: key for key, name in review["champions"].items()}
    for item in items:
        if item["who"] in champions:
            item["subject"] = champions[item["who"]]
    return review, items


def saved(request: Request, mid: str | None = None):
    query = select(table).order_by(table.c.match_id, table.c.advice_id)
    if mid:
        query = query.where(table.c.match_id == mid)
    with request.app.state.engine.connect() as db:
        return [
            {"match_id": r.match_id, "advice_id": r.advice_id, **r.data}
            for r in db.execute(query)
        ]


@router.get("", include_in_schema=False)
def page():
    return FileResponse(ROOT / "frontend/grading.html")


@router.get("/summary")
def summary(request: Request):
    rows = saved(request)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["match_id"]] = counts.get(r["match_id"], 0) + 1
    scores = defaultdict(list)
    for row in rows:
        for category, rating in row.get("rubric", {}).items():
            scores[category].append(rating["score"])
    rubric = {}
    for category, values in scores.items():
        numeric = [x for x in values if x != "N/A"]
        rubric[category] = {
            "rated": len(numeric),
            "na": len(values) - len(numeric),
            "average": round(sum(numeric) / len(numeric), 2) if numeric else None,
        }
    return {**summarize(rows), "matches": counts, "rubric": rubric}


@router.get("/matches")
def picks(request: Request):
    """채점할 경기로 골라 둔 목록과 이미 채점한 경기. 목록은 이 PC에만 있다."""
    try:
        chosen = json.loads(PICKS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        chosen = []
    counts: dict[str, int] = {}
    for r in saved(request):
        if r["match_id"].startswith("rec_"):
            continue
        counts[r["match_id"]] = counts.get(r["match_id"], 0) + 1
    # champion 이 있으면 그 챔피언의 조언만 연다 (내 경기)
    rows = [
        {k: c[k] for k in ("id", "label", "champion") if k in c or k != "champion"}
        for c in chosen
    ]
    known = {r["id"] for r in rows}
    rows += [{"id": m, "label": "내가 연 경기"} for m in counts if m not in known]
    return [{**r, "graded": counts.get(r["id"], 0)} for r in rows]


@router.get("/export")
def export(request: Request):
    return JSONResponse(
        {"format": "advice-grades-1", "grades": saved(request)},
        headers={
            "Content-Disposition": 'attachment; filename="advice-grades.json"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/lessons")
def lessons(request: Request):
    """AI에게 가르칠 내용(장면 정보 포함)과 판단 기준만 내려받는다."""
    rows = [
        {
            "match_id": g["match_id"],
            "advice_id": g["advice_id"],
            "scene": {k: v for k, v in g["original"].items() if k != "do"},
            "advice": g["original"]["do"],
            "corrected": g["edited"] or None,
            "verdict": g["verdict"],
            "reasons": g["reasons"],
            "lesson": g.get("lesson", ""),
            "interview": g.get("interview"),
        }
        for g in saved(request)
        if g.get("lesson") or g.get("interview")
    ]
    return JSONResponse(
        {
            "format": "scene-lessons-1",
            "lessons": rows,
            "principles": all_principles(request.app.state.engine),
        },
        headers={
            "Content-Disposition": 'attachment; filename="scene-lessons.json"',
            "Cache-Control": "private, no-store",
        },
    )


def existing_item(mid: str, advice_id: str, request: Request):
    if mid.startswith("rec_"):
        items = recording_items(mid)
    else:
        items = saved_advice(request, mid)
        for g in saved(request, mid):
            if g["advice_id"] == advice_id:
                return g["original"]
        if not any(i["id"] == advice_id for i in items):
            _, items = items_of(mid, request)
    return next((i for i in items if i["id"] == advice_id), None)


@router.get("/questions/archive")
def archive(request: Request, recordings: bool = False):
    """기존 조언과 채점 스냅샷을 읽는다. Riot 재조회 없이 질문할 수 있다."""
    grades = {(g["match_id"], g["advice_id"]): g for g in saved(request)}
    groups = defaultdict(dict)
    skipped = 0
    if recordings:
        for folder in sorted(
            (artifact_root() / "recordings").glob("rec_*"), reverse=True
        ):
            try:
                for item in recording_items(folder.name):
                    groups[folder.name][item["id"]] = item
            except (KeyError, TypeError, ValueError, OSError, HTTPException):
                skipped += 1
    else:
        for (mid, aid), grade in grades.items():
            if re.fullmatch(r"KR_[0-9]{1,20}", mid):
                groups[mid][aid] = {"id": aid, **grade["original"]}
        with request.app.state.engine.connect() as db:
            for row in db.execute(select(ai_advice)):
                for item in row.data["items"]:
                    groups[row.match_id][item["id"]] = {**item, "subject": row.champion}
    rows = []
    for mid, group in groups.items():
        videos = []
        if not recordings:
            try:
                videos = footage(mid)["items"]
            except (OSError, ValueError, HTTPException):
                skipped += 1
        for aid, item in group.items():
            rows.append(
                {
                    **item,
                    "mid": mid,
                    "grade": grades.get((mid, aid)),
                    "videos": [item["recorded"]] if recordings else videos,
                }
            )
    return {"items": rows, "skipped": skipped, "matches": len(groups)}


@router.get("/{mid}")
def match_items(mid: str, request: Request):
    review, items = items_of(mid, request)
    grades = {g["advice_id"]: g for g in saved(request, mid)}
    for item in items:
        item["grade"] = grades.pop(item["id"], None)
    return {
        "match_id": mid,
        "teams": review["teams"],
        "champions": review["champions"],
        "items": items,
        # 규칙이 바뀌어 지금은 나오지 않는 조언의 채점
        "outdated": len(grades),
    }


@router.post("/{mid}/{advice_id}/question")
def question(mid: str, advice_id: str, request: Request):
    item = existing_item(mid, advice_id, request)
    if not item:
        raise HTTPException(404, "경기를 다시 열어 주세요.")
    grade = next((g for g in saved(request, mid) if g["advice_id"] == advice_id), {})
    return ask(item, grade.get("verdict"))


@router.put("/{mid}/{advice_id}")
def save(mid: str, advice_id: str, body: Grade, request: Request):
    item = existing_item(mid, advice_id, request)
    if item is None:
        raise HTTPException(404, "이 경기의 조언이 아닙니다. 경기를 다시 여세요.")
    data = body.model_dump()
    if data["edited"] == item["do"].strip():
        data["edited"] = ""  # 고친 내용이 원래 문장과 같다
    where = (table.c.match_id == mid) & (table.c.advice_id == advice_id)
    with request.app.state.engine.begin() as db:
        missing = {"interview", "rubric"} - body.model_fields_set
        if body.model_fields_set == {"rubric"}:
            missing.update({"verdict", "reasons", "edited", "note", "lesson"})
        if missing:
            old = db.scalar(select(table.c.data).where(where)) or {}
            for key in missing:
                data[key] = old.get(key, data[key])
        if not any(data.values()):
            db.execute(delete(table).where(where))
            return {"grade": None}
        data["original"] = {
            k: item[k]
            for k in (
                *("side", "group", "title", "at_ms", "kind", "who", "when", "do"),
                "clips",
            )
        }
        if subject := item.get("subject"):
            data["original"]["subject"] = subject
        data["graded_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        db.execute(
            insert(table)
            .values(match_id=mid, advice_id=advice_id, data=data)
            .on_conflict_do_update(
                index_elements=["match_id", "advice_id"], set_={"data": data}
            )
        )
    return {"grade": data}

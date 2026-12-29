"""리포트 검수 API. 이 PC의 화면에서만 쓴다."""

from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

from chronos.api.video import local_only
from chronos.feedback import service
from chronos.feedback.service import FeedbackInput, Status, Tag
from chronos.paths import ROOT

router = APIRouter(dependencies=[Depends(local_only)])
PATH = "/analyses/{run_id}/scenes/{scene_id}/feedback"


@router.get("/review", include_in_schema=False)
def page():
    return FileResponse(ROOT / "frontend/review.html")


def _run(work, *args):
    try:
        return work(*args)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except service.Conflict as exc:
        raise HTTPException(
            409,
            "다른 화면에서 먼저 저장했습니다. 최신 검수를 불러온 뒤 다시 저장하세요.",
        ) from exc
    except service.Rejected as exc:
        raise HTTPException(
            422, {"message": "검수 내용을 확인하세요.", "problems": exc.problems}
        ) from exc
    except ValueError as exc:
        raise HTTPException(409, "저장된 근거를 읽을 수 없습니다.") from exc


@router.get(PATH)
def read(run_id: str, scene_id: str, request: Request):
    return _run(service.history, request.app.state.engine, run_id, scene_id)


@router.post(PATH, status_code=201)
def create(run_id: str, scene_id: str, body: FeedbackInput, request: Request):
    return _run(service.save, request.app.state.engine, run_id, scene_id, body)


@router.get("/feedback")
def listing(
    request: Request,
    status: Status | None = None,
    tag: Tag | None = None,
    scene_type: str | None = None,
    patch: str | None = None,
    model: str | None = None,
    output_source: str | None = None,
    reviewer: str | None = None,
    since: date | None = None,
    until: date | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """기간은 마지막 검수 날짜이며 이 PC의 시간대를 쓴다."""
    exact = {
        "status": status,
        "scene_type": scene_type,
        "patch": patch,
        "model": model,
        "output_source": output_source,
        "reviewer_id": reviewer,
    }

    def keep(row):
        if any(v is not None and row[k] != v for k, v in exact.items()):
            return False
        if tag and tag not in row["error_tags"]:
            return False
        if since or until:
            if not row["reviewed_at"]:
                return False
            day = datetime.fromisoformat(row["reviewed_at"]).astimezone().date()
            return (not since or day >= since) and (not until or day <= until)
        return True

    rows = service.queue(request.app.state.engine)
    found = [r for r in rows if keep(r)]
    options = {
        k: sorted({r[k] for r in rows if r[k]})
        for k in ("scene_type", "patch", "model", "reviewer_id")
    }
    return {
        "total": len(found),
        "items": found[offset : offset + limit],
        "options": options,
    }

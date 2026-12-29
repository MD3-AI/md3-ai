"""어느 경기에나 쓰는 판단 기준(상황·판단·이유). 이 PC의 SQLite에만 저장한다."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, insert, select, update

from chronos.api.video import local_only
from chronos.storage.database import coach_principles as table

# /grading/{경기 번호} 보다 먼저 등록해야 한다
router = APIRouter(prefix="/grading/principles", dependencies=[Depends(local_only)])


class Principle(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    situation: str = Field(min_length=2, max_length=300)
    judgment: str = Field(min_length=2, max_length=500)
    reason: str = Field(default="", max_length=500)


def all_principles(engine) -> list[dict]:
    with engine.connect() as db:
        rows = [{"id": r.principle_id, **r.data} for r in db.execute(select(table))]
    return sorted(rows, key=lambda r: (r["saved_at"], r["id"]), reverse=True)


def _data(body: Principle) -> dict:
    now = datetime.now(UTC).isoformat(timespec="milliseconds")
    return {**body.model_dump(), "saved_at": now}


@router.get("")
def listing(request: Request):
    return all_principles(request.app.state.engine)


@router.post("", status_code=201)
def add(body: Principle, request: Request):
    key, data = uuid4().hex, _data(body)
    with request.app.state.engine.begin() as db:
        db.execute(insert(table).values(principle_id=key, data=data))
    return {"id": key, **data}


@router.put("/{key}")
def change(key: str, body: Principle, request: Request):
    data = _data(body)
    with request.app.state.engine.begin() as db:
        done = db.execute(
            update(table).where(table.c.principle_id == key).values(data=data)
        )
    if not done.rowcount:
        raise HTTPException(404, "이미 지운 판단 기준입니다.")
    return {"id": key, **data}


@router.delete("/{key}", status_code=204)
def remove(key: str, request: Request):
    with request.app.state.engine.begin() as db:
        db.execute(delete(table).where(table.c.principle_id == key))

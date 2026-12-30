"""채점 화면에서 로컬 언어 모델로 죽은 장면을 분석한다. 가르친 내용은 이 PC 밖으로 나가지 않는다."""

import os
from datetime import UTC, datetime
from threading import Lock, Thread

from dotenv import dotenv_values
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from chronos.agents.llm import DEFAULT_URL, LLMClient, LLMError, OllamaClient
from chronos.agents.scene_coach import (
    PROMPT_VERSION,
    coach,
    pick_lessons,
    pick_principles,
    principle_text,
)
from chronos.analysis.coaching import clock
from chronos.analysis.death_facts import death_scenes
from chronos.api.match_review import load_view
from chronos.api.principles import all_principles
from chronos.api.video import local_only
from chronos.paths import ROOT
from chronos.storage.database import advice_grades, ai_advice, data_id

DEFAULT_MODEL = "qwen3:14b"  # 8b 는 같은 장면에서 뜻이 안 통하는 조언이 많았다
router = APIRouter(prefix="/grading", dependencies=[Depends(local_only)])
lock = Lock()
state = {"status": "idle", "message": ""}


def model() -> LLMClient:
    """버튼을 눌렀을 때만 쓴다. .env 의 LLM_MODEL 이 있으면 그 모델."""
    local = dotenv_values(ROOT / ".env")

    def read(key: str, default: str) -> str:
        return (os.getenv(key) or local.get(key) or default).strip()

    return OllamaClient(
        read("LLM_MODEL", DEFAULT_MODEL),
        read("OLLAMA_BASE_URL", DEFAULT_URL),
        context=12_288,
    )


def taught(engine) -> list[dict]:
    """사람이 고치거나 설명을 적은 조언 전부. 개인 메모는 넣지 않는다."""
    with engine.connect() as db:
        rows = [(r.advice_id, r.data) for r in db.execute(select(advice_grades))]

    def explanation(g):
        parts = [g["lesson"]] if g.get("lesson") else []
        if qa := g.get("interview"):
            parts.append("채점자 답변: " + qa["answer"])
        return "\n".join(parts)

    return [
        {
            "id": key,
            **{k: g["original"][k] for k in ("who", "when", "title", "do")},
            **{k: g.get(k) for k in ("verdict", "edited")},
            "lesson": explanation(g),
        }
        for key, g in rows
        if g.get("lesson") or g.get("edited") or g.get("interview")
    ]


def saved_advice(request: Request, mid: str) -> list[dict]:
    query = select(ai_advice).where(ai_advice.c.match_id == mid)
    with request.app.state.engine.connect() as db:
        return [item for r in db.execute(query) for item in r.data["items"]]


def _say(status: str, message: str) -> None:
    state.update(status=status, message=message)


def _run(engine, mid: str, champion: str, llm: LLMClient) -> None:
    try:
        view, items = load_view(mid)
        me = next(p for p in view.players.values() if p.key == champion)
        names = [p.name for p in view.players.values()]
        scenes, lessons = death_scenes(view, items, me.pid), taught(engine)
        principles = all_principles(engine)
        out, used, followed, dropped = [], set(), set(), 0
        for i, scene in enumerate(scenes, 1):
            _say("working", f"AI가 죽은 장면을 분석하고 있습니다. {i} / {len(scenes)}")
            picked = pick_lessons(scene, me.name, lessons, names)
            rules = pick_principles(scene, me.name, principles, names)
            earlier = [x["do"] for x in out]
            answer = coach(scene, me.name, names, picked, llm, earlier, rules)
            if answer is None:
                dropped += 1
                continue
            used |= set(answer["lesson_ids"])
            followed |= set(answer["principle_ids"])
            at = scene["at_ms"]
            out.append(
                {
                    "id": data_id("ai", mid, champion, at, answer["advice"]),
                    "side": "blue" if me.team == 100 else "red",
                    "group": "AI 분석",
                    "title": f"{scene['place']} · {scene['killer']}에게 죽음",
                    "at_ms": at,
                    "kind": "ai",
                    "who": me.name,
                    "when": f"{clock(at)} {answer['why']}",
                    "do": answer["advice"],
                    "clips": scene["clips"],
                    "ai": {
                        "facts": [scene["facts"][k] for k in answer["fact_ids"]],
                        "lessons": [
                            x["lesson"] or x["edited"]
                            for x in picked
                            if x["id"] in answer["lesson_ids"]
                        ],
                        "principles": [
                            principle_text(x)
                            for x in rules
                            if x["id"] in answer["principle_ids"]
                        ],
                    },
                }
            )
        if not out:
            _say("error", "검사를 통과한 AI 조언이 없어 이전 결과를 그대로 둡니다.")
            return
        data = {
            "items": out,
            "model": llm.model,
            "prompt_version": PROMPT_VERSION,
            "lesson_ids": [x["id"] for x in lessons],
            "principle_ids": [x["id"] for x in principles],
            "made_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        with engine.begin() as db:
            db.execute(
                insert(ai_advice)
                .values(match_id=mid, champion=champion, data=data)
                .on_conflict_do_update(
                    index_elements=["match_id", "champion"], set_={"data": data}
                )
            )
        note = f" 믿기 어려운 답 {dropped}개는 뺐습니다." if dropped else ""
        _say(
            "ready",
            f"AI 조언 {len(out)}개를 만들었습니다. 판단 기준 {len(principles)}개 중 {len(followed)}개, "
            f"가르친 내용 {len(lessons)}개 중 {len(used)}개를 썼습니다.{note}",
        )
    except LLMError:
        _say("error", "AI가 답하지 않습니다. Ollama가 켜져 있는지 확인하세요.")
    except HTTPException as exc:
        _say("error", str(exc.detail))
    except Exception:  # 백그라운드 작업이라 화면에 알리지 않으면 멈춘 것처럼 보인다
        _say("error", "AI 분석 중 오류가 났습니다. 다시 시도하세요.")
        raise
    finally:
        lock.release()


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    champion: str = Field(pattern=r"^[a-z0-9]{1,30}$")


@router.get("/ai/status")
def status():
    return state


@router.post("/{mid}/ai", status_code=202)
def analyze(body: Ask, request: Request, mid: str = Path(pattern=r"^KR_[0-9]{1,20}$")):
    view, _ = load_view(mid)
    if body.champion not in {p.key for p in view.players.values()}:
        raise HTTPException(422, "이 경기에 없는 챔피언입니다.")
    llm = model()
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "이미 AI가 분석하고 있습니다. 잠시 기다려 주세요.")
    _say("working", "AI를 준비하고 있습니다.")
    engine = request.app.state.engine
    Thread(target=_run, args=(engine, mid, body.champion, llm), daemon=True).start()
    return state

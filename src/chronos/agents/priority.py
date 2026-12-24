"""검증한 선택지의 표시 순서만 로컬 모델에 맡긴다."""

import json
import os
import re
from http.client import HTTPException
from time import perf_counter
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from chronos.agents.coach import CoachingCard

VERSION = "choice-order-v3"
TIMEOUT = 75


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def generate(model, context):
    payload = {
        "model": model,
        "stream": False,
        "think": False,
        "keep_alive": "2m",
        "format": {
            "type": "object",
            "properties": {
                "scene_id": {"type": "string", "enum": [context["scene_id"]]},
                "action": {
                    "type": "string",
                    "enum": [c["action"] for c in context["choices"]],
                },
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["scene_id", "action", "evidence_ids"],
            "additionalProperties": False,
        },
        "options": {"temperature": 0, "num_predict": 180},
        "prompt": (
            "당신은 리그 오브 레전드 복기 코치입니다. 상황에 명시된 조건을 직접 점검하기 가장 좋은 선택지 하나를 고르세요. 선택지 순서는 무작위입니다. 조건과의 관련성, 바로 실행할 수 있는지, 안전성 순으로 비교하세요. "
            "scene_id, action, evidence_ids 세 필드만 JSON으로 출력하세요. "
            "해당 선택지의 근거 ID 배열을 그대로 복사하세요. "
            + json.dumps(context, ensure_ascii=False)
        ),
    }
    request = Request(
        "http://127.0.0.1:11434/api/generate",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(ProxyHandler({}), NoRedirect).open(
        request, timeout=TIMEOUT
    ) as response:
        result = json.loads(response.read(65536))
        if result["done"] is not True or result.get("done_reason") == "length":
            raise ValueError("incomplete")
        return result["response"]


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate")
    return fields


def prioritize(card: CoachingCard):
    """입력은 build_card의 검증을 마친 카드로 제한한다."""
    model = os.getenv("CHRONOS_COACH_MODEL", "").strip()
    return select_order(card, model)


def select_order(card: CoachingCard, model: str):
    started = perf_counter()
    log = {
        "elapsed_ms": 0,
        "scene_id": card.scene_id,
        "prompt_version": VERSION,
        "timeout_seconds": TIMEOUT,
        "attempts": 0,
        "mode": "template",
        "warnings": [],
    }
    if card.mode == "hold" or not model:
        return card, log
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,100}", model) or "cloud" in model.lower():
        log["warnings"].append("invalid_local_model")
        return card, log
    log["model"] = model
    context = {
        "scene_id": card.scene_id,
        "decision_ms": card.decision_ms,
        "situation": card.message,
        "choices": [item.model_dump(mode="json") for item in card.choices],
    }
    first = None
    invalid = 0
    # 응답 형식 오류에는 전체 요청당 재생성 한 번만 허용한다.
    for attempt in range(1, 4):
        log["attempts"] = attempt
        try:
            raw = generate(model, context)
            result = json.loads(raw, object_pairs_hook=unique_fields)
            selected = next(
                (
                    item
                    for item in card.choices
                    if result
                    == {
                        "scene_id": card.scene_id,
                        "action": item.action,
                        "evidence_ids": item.evidence_ids,
                    }
                ),
                None,
            )
            if selected is None:
                log["warnings"].append("invalid_selection")
            elif first is None:
                first = selected
                context = {**context, "choices": context["choices"][::-1]}
                continue
            elif first != selected:
                log["warnings"].append("order_sensitive")
                break
            else:
                log.update(
                    mode="local_order", first_action=selected.action, order_checked=True
                )
                card = card.model_copy(
                    update={
                        "choices": [
                            selected,
                            *[
                                item
                                for item in card.choices
                                if item.action != selected.action
                            ],
                        ]
                    }
                )
                break
        except (KeyError, TypeError, ValueError, RecursionError):
            log["warnings"].append("invalid_response")
        except (OSError, HTTPException):
            log["warnings"].append("model_unavailable")
            break
        invalid += 1
        if invalid >= 2:
            break
    log["elapsed_ms"] = round((perf_counter() - started) * 1000)
    return card, log

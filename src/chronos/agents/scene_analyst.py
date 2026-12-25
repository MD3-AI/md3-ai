"""화면에서 잰 사실을 로컬 모델이 해석하고 대안을 만든다. 코드가 검사한 답만 보여 준다.

모델에 주는 것: 판단 시점까지의 사실뿐이다. 이후 화면은 주지 않는다.
검사하는 것: 인용한 근거가 있는지, 숫자가 인용한 근거에 있는지, 인원·체력 비교를 거꾸로 읽지
않았는지, 결과 단정·확률·비난이 없는지. 두 번 실패하면 해석 없이 사실만 보여 준다.

제한: 숫자가 없는 그럴듯한 거짓말은 다 막지 못한다. 화면에 근거를 항상 함께 보여 준다.
"""

from __future__ import annotations

import json
import re
from time import perf_counter
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from chronos.agents.llm import LLMClient, LLMError
from chronos.features.clip_facts import ClipFacts

PROMPT_VERSION = "scene-3"
MAX_ATTEMPTS = 2
Text = Annotated[str, Field(min_length=6, max_length=220)]

SYSTEM = """너는 리그 오브 레전드 복기 코치다. 이미 끝난 경기의 한 순간을 화면에서 잰 사실로 분석한다.
- numbers 와 health 는 우리 팀 기준이다. 자료의 compare 값을 그대로 옮긴다.
- reading: 사실 두세 개를 연결해 이 순간의 핵심을 두 문장으로 해석한다. 무엇이 부담이고 무엇이 기회인지 쓴다.
- options: directions 의 방향마다 하나씩, 순서대로 두 개를 쓴다.
  action 은 그 방향을 이 장면에 맞게 구체화한 행동이다.
  condition 은 그 행동을 골라도 되는지 영상에서 확인할 조건이다. "~라면"으로 끝낸다.
  cost 는 그 행동을 골랐을 때 우리 팀이 포기하거나 감수하는 것이다.
- check: 영상을 다시 보며 확인할 질문 하나.
- facts 에는 그 문장이 기대는 사실의 이름만 적는다.
- 자료에 없는 챔피언 이름, 아이템, 위치, 시야, 스킬 상태를 사실처럼 쓰지 않는다. 모르면 condition 이나 check 에서 묻는다.
- 숫자를 쓰면 그 숫자가 나온 사실을 facts 에 꼭 넣는다. 자료에 없는 숫자, 결과, 승률, 정답, 비난을 쓰지 않는다.
- 상대 인원이 더 많으면 이미 불리한 상태이고, 물러나는 행동의 부담은 자리나 기회를 내주는 것이다.
- 모든 문장은 짧고 자연스러운 한국어 존댓말(~해요)로 쓴다. JSON 으로만 답한다."""

# 작은 모델이 문장의 역할을 헷갈리지 않게 보여 주는 예. 실제 장면과 다른 상황이다
_EXAMPLE_IN = {
    "compare": {"numbers": "ahead", "health": "behind"},
    "facts": {
        "count": "판단 직전 화면에 우리 팀 4명, 상대 팀 2명이 보임",
        "weakest": "화면 속 체력이 가장 낮은 챔피언은 우리 팀 약 20%, 상대 팀 약 70%",
        "health": "보인 챔피언의 평균 체력은 상대 팀이 더 많음",
    },
    "directions": [
        "인원이 많을 때 함께 교전하기",
        "체력이 낮은 아군을 먼저 빼기",
    ],
}
_EXAMPLE_OUT = {
    "numbers": "ahead",
    "health": "behind",
    "reading": "인원은 우리 팀이 많지만 평균 체력은 상대보다 낮아요. 체력이 약 20%인 아군이 먼저 맞으면 많은 인원의 이점이 금방 사라질 수 있어요.",
    "reading_facts": ["count", "weakest", "health"],
    "options": [
        {
            "action": "체력이 남은 아군이 앞에 서서 상대 한 명을 함께 노려요",
            "condition": "앞에 설 아군이 가까이 있고 같은 상대를 바로 공격할 수 있었다면",
            "cost": "체력이 낮은 아군이 뒤에서 노출될 수 있어요",
            "facts": ["count", "weakest"],
        },
        {
            "action": "체력이 약 20%인 아군을 먼저 뒤로 보내고 나머지가 거리를 유지해요",
            "condition": "상대가 바로 따라붙지 못하는 거리였다면",
            "cost": "인원이 많은 순간에 싸울 기회를 놓칠 수 있어요",
            "facts": ["weakest"],
        },
    ],
    "check": "체력이 낮은 아군과 가장 가까운 상대 사이에 다른 아군이 서 있었나요?",
}

_BANNED = {
    "확률이나 승률을 쓰지 않는다": r"승률|확률|퍼센트",
    "결과를 보장하지 않는다": r"무조건|반드시\s*이|확실히|틀림없|보장|이길 수 있",
    "하나를 정답이라고 하지 않는다": r"정답|최선의|유일한",
    "플레이어를 탓하지 않는다": r"실수|잘못|멍청|한심|탓",
    "이후 결과를 쓰지 않는다": r"죽었|사망했|처치했|처치당|전멸|패배|이겼",
    "한국어로만 쓴다": r"[\u3040-\u30ff\u4e00-\u9fff\u0400-\u04ff]|[A-Za-z]{3,}",
}
# 화면 측정으로는 알 수 없는 것. 해석에서는 막고 조건과 질문에서는 허용한다
_UNSEEN = (
    r"스킬|궁극기|점멸|쿨타임|아이템|골드|와드|시야|정글|드래곤|바론|포탑|타워|미니언"
)
# "한 명을 노려요"는 인원 관측이 아니라 대상을 말하는 표현이라 세지 않는다
_KOREAN_COUNT = {"두": 2, "세": 3, "네": 4, "다섯": 5}
_WRONG_WAY = {
    "ahead": r"{0}[^.]{{0,8}}(열세|불리|부족|적어|적은|밀리)",
    "behind": r"{0}[^.]{{0,8}}(우세|우위|유리|앞서)",
    "even": r"{0}[^.]{{0,8}}(열세|우세|우위)",
}


class Option(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Text
    condition: Text
    cost: Text
    facts: list[str] = Field(min_length=1, max_length=6)


class Analysis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    numbers: Literal["behind", "even", "ahead"]
    health: Literal["behind", "even", "ahead", "unknown"]
    reading: Annotated[str, Field(min_length=20, max_length=400)]
    reading_facts: list[str] = Field(min_length=1, max_length=6)
    options: list[Option] = Field(min_length=2, max_length=2)
    check: Text


def directions(facts: ClipFacts) -> list[str]:
    """비교할 두 방향. 실제 행동과 조건은 모델이 장면에 맞게 쓴다."""
    weakest = next(
        (e.payload for e in facts.evidence if e.evidence_id == "weakest"), None
    )
    if facts.numbers == "ahead":
        engage = "인원이 많을 때 함께 교전하기"
    elif weakest and weakest["theirs"] <= 40:
        engage = "체력이 낮은 상대 한 명만 짧게 노리기"
    elif facts.numbers == "even":
        engage = "아군과 동시에 한 명을 노려 교전하기"
    else:
        engage = "깊게 들어가지 않고 견제하며 아군을 기다리기"
    if weakest and weakest["ours"] <= 40:
        leave = "체력이 낮은 아군을 먼저 빼기"
    elif facts.numbers == "behind":
        leave = "인원이 맞춰질 때까지 뒤로 물러나기"
    else:
        leave = "교전을 늦추고 거리를 유지하기"
    return [engage, leave]


def answer_schema(facts: ClipFacts) -> dict[str, Any]:
    ids = {
        "type": "array",
        "items": {"type": "string", "enum": list(facts.text())},
        "minItems": 1,
    }
    text = {"type": "string"}

    def obj(**props):
        return {"type": "object", "properties": props, "required": list(props)}

    return obj(
        numbers={"type": "string", "enum": [facts.numbers]},
        health={"type": "string", "enum": [facts.health or "unknown"]},
        reading=text,
        reading_facts=ids,
        options={
            "type": "array",
            "minItems": 2,
            "maxItems": 2,
            "items": obj(action=text, condition=text, cost=text, facts=ids),
        },
        check=text,
    )


def _numbers(text: str) -> set[int]:
    found = {int(n) for n in re.findall(r"\d+", text)}
    words = re.findall(r"(두|세|네|다섯)\s*명", text)
    return found | {_KOREAN_COUNT[w] for w in words}


def check_answer(raw: str, facts: ClipFacts) -> tuple[Analysis | None, list[str]]:
    try:
        answer = Analysis.model_validate(json.loads(raw))
    except (ValidationError, ValueError, RecursionError):
        return None, ["정해진 JSON 모양과 글 길이를 지킨다"]
    known = facts.text()
    problems: list[str] = []
    if (answer.numbers, answer.health) != (facts.numbers, facts.health or "unknown"):
        problems.append("compare 값을 그대로 옮긴다")
    parts = [(answer.reading, answer.reading_facts)]
    parts += [(f"{o.action} {o.condition} {o.cost}", o.facts) for o in answer.options]
    parts.append((answer.check, list(known)))
    for text, cited in parts:
        if not set(cited) <= set(known):
            problems.append("자료에 있는 사실 이름만 적는다")
            continue
        if not _numbers(text) <= _numbers(" ".join(known[c] for c in cited)):
            problems.append("숫자는 인용한 사실에 있는 것만 쓴다")
        problems += [why for why, rule in _BANNED.items() if re.search(rule, text)]
        for word, value in (
            ("(인원|수적|숫자)", facts.numbers),
            ("체력", facts.health),
        ):
            if value and re.search(_WRONG_WAY[value].format(word), text):
                problems.append(f"{word.strip('()')} 비교를 거꾸로 쓰지 않는다")
    if re.search(_UNSEEN, answer.reading):
        problems.append("reading 에는 자료에 없는 스킬, 시야, 오브젝트를 쓰지 않는다")
    a, b = answer.options
    if any(getattr(a, k) == getattr(b, k) for k in ("action", "condition", "cost")):
        problems.append("두 행동의 action, condition, cost 를 서로 다르게 쓴다")
    return answer, list(dict.fromkeys(problems))


def analyze_scene(
    facts: ClipFacts, llm: LLMClient | None
) -> tuple[Analysis | None, dict[str, Any]]:
    """(검사를 통과한 분석 또는 None, 실행 기록). 모델이 실패해도 예외를 내지 않는다."""
    trace: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION,
        "model": llm.model if llm else None,
        "attempts": 0,
        "elapsed_ms": 0,
        "warning": None,
        "violations": [],
    }
    if facts.hold_reason or llm is None:
        return None, trace
    started = perf_counter()
    brief = {
        "compare": {"numbers": facts.numbers, "health": facts.health or "unknown"},
        "facts": facts.text(),
        "directions": directions(facts),
    }
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": json.dumps(_EXAMPLE_IN, ensure_ascii=False)},
        {"role": "assistant", "content": json.dumps(_EXAMPLE_OUT, ensure_ascii=False)},
        {"role": "user", "content": json.dumps(brief, ensure_ascii=False)},
    ]
    accepted = None
    trace["warning"] = "llm_rejected"
    while trace["attempts"] < MAX_ATTEMPTS:
        trace["attempts"] += 1
        try:
            raw = llm.generate(messages, answer_schema(facts))
        except LLMError as exc:
            trace["warning"] = f"llm_failed:{exc}"
            break
        answer, problems = check_answer(raw, facts)
        if not problems:
            accepted, trace["warning"] = answer, None
            break
        trace["violations"] += problems
        messages += [
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": f"고칠 점: {'. '.join(problems)}. 전체를 다시 답해.",
            },
        ]
    trace["elapsed_ms"] = round((perf_counter() - started) * 1000)
    return accepted, trace

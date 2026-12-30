"""죽은 장면마다 언어 모델이 조언을 쓴다. 사람이 적은 '가르칠 내용'을 함께 읽어 따른다.

모델 가중치를 바꾸는 학습이 아니다. 비슷한 장면의 가르칠 내용을 골라 질문에 넣는 방식이라
적는 즉시 다음 분석부터 반영되고, 지우면 바로 빠진다.

순서: 장면의 사실 + 가르칠 내용 → 모델 → 검사 → 실패하면 한 번만 다시 → 그래도 실패하면 버린다.
인용 근거의 수치와 일부 판단 조건을 확인한다. 그럴듯한 거짓말은 놓칠 수 있어 사람이 채점한다.
"""

import json
import re
from collections.abc import Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

from chronos.agents.advice_checks import (
    PLACES,
    repeated_purchase,
    rule_problem,
    supported,
)
from chronos.agents.llm import LLMClient

PROMPT_VERSION = "scene-coach-6"
MAX_ATTEMPTS = 2
MAX_LESSONS = 6
MAX_PRINCIPLES = 6
MIN_CHARS, MAX_CHARS = 30, 400

SYSTEM = """너는 리그 오브 레전드 복기 코치다. 끝난 경기에서 한 선수가 죽은 장면 하나를 보고 그 선수에게 짧게 조언한다.

근거:
- 수치와 장소를 쓰면 해당 사실을 fact_ids에 넣는다. 최소 수치는 최소라고 적고 인원은 아군과 적을 구분한다.
- 이 장면에서 일어난 일은 "사실"에 적힌 것뿐이다. 체력, 원콤 여부, 스킬이 맞았는지, 웨이브, 시야, 쿨타임은 기록에 없으니 말하지 않는다.
- "가르침"은 다른 장면을 보고 코치가 알려 준 판단 기준이다. 기준만 가져오고, 가르침에 나온 체력·위치·챔피언 이야기를 이 장면의 일로 옮기지 않는다. 조건이 맞지 않는 가르침은 쓰지 않는다.
- "판단 기준"은 코치가 정한 일반 원칙이다. "상황"이 이 장면의 사실과 맞을 때만 따르고, 쓴 기준의 번호를 principle_ids 에 적는다. 상황에 숫자가 있으면 사실의 숫자와 먼저 비교한다(예: "골드 1500 이상"인데 사실이 "최소 900"이면 쓰지 않는다). 맞는지 사실로 알 수 없어도 쓰지 않는다.

순서:
1. lesson_use: 이 장면에 맞는 판단 기준이나 가르침을 한 문장으로. 없으면 "없음".
2. why: 죽은 까닭 가운데 가장 큰 것 하나를 한 문장으로. 몇 대 몇이었는지, 주고받은 결과, 레벨 차이, 들고 있던 골드, 라인 상태에서 고른다.
3. advice: 그 까닭을 고치는 행동을 두 문장으로. 언제, 누구의 어떤 스킬을, 어떻게 할지 쓴다.

지킬 것:
- "이미 한 조언"과 다른 이야기를 한다. 마법 저항력 아이템 이야기를 이미 했으면 다시 하지 않는다.
- "주의하세요", "거리를 유지하세요"처럼 누구에게나 할 말로 끝내지 않는다.
- 아이템은 "사실"에 이름이 나온 것만 말한다.
- 이긴다고 보장하거나 탓하지 않는다. 한국어 존댓말(~해요, ~하세요)로만 쓴다. F1, L1, P1 같은 번호는 문장에 쓰지 않는다.
JSON 으로만 답한다."""

HINTS = {
    "json": "정해진 JSON 모양으로만 답한다",
    "length": "advice 를 두세 문장으로 쓴다",
    "number": "인용한 사실의 숫자, 단위, 최소 표현과 아군·적 구분을 그대로 유지한다",
    "rule": "조건이 확인되지 않거나 행동이 반대인 판단 기준을 빼고 다시 쓴다",
    "place": "현재 인용한 기록에 없는 위치를 지운다",
    "champion": "이 장면의 사실에 나오지 않는 챔피언을 지운다",
    "item": "사실에 나오지 않는 아이템 이름을 지운다",
    "not_korean": "한국어로만 쓴다",
    "guarantee": "이긴다고 보장하는 말을 지운다",
    "unseen": "체력, 원콤, 웨이브 위치, 시야, 스킬 쿨은 이 장면 기록에 없으므로 그 말을 지운다",
    "repeat": "이미 한 조언과 다른, 이 장면만의 이유와 행동을 쓴다",
    "ids": "문장에서 F1, L1, P1 같은 번호를 지운다",
}
NOT_KOREAN = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\u0400-\u04ff]")
UNSEEN = re.compile(r"원콤|체력|웨이브\s*(의\s*)?(위치|상태)|시야|쿨다운|쿨타임")
GUARANTEE = re.compile(r"무조건|승률|확률|틀림없|이길 수 있었|반드시 이")


# "사망", "교전", "했을 때"는 모든 사망 장면에서 흔해 검색 근거로 쓰지 않는다.
LOCATION = re.compile(
    r"(?<![가-힣])(?:탑|미드|바텀|봇|강가|정글|본진)(?=에서|으로|에|의|쪽|라인|[이가는을를]|[^가-힣]|$)"
)
OBJECTIVE = re.compile(r"바론|드래곤|(?<![가-힣])용(?=을|이|의|에|[^가-힣]|$)|전령")
TOPIC = re.compile(
    r"마법\s*피해|물리\s*피해|고정\s*피해|골드|레벨|포탑|라인전|마법\s*저항력|\bCS",
    re.IGNORECASE,
)


def _normalize(text: str) -> str:
    return {"봇": "바텀", "드래곤": "용"}.get(text, text)


def _relevance(scene: Mapping[str, Any], context: str, names: Sequence[str]) -> int:
    facts = list(scene["facts"].values())
    known = " ".join(facts)
    # 역할이나 소속 라인에 등장하는 지명은 실제 사망 장소와 다를 수 있다.
    place = scene.get("place") or known.split("에서", 1)[0]
    score = 0
    for pattern, source in ((LOCATION, place), (OBJECTIVE, known)):
        wanted = {_normalize(w) for w in pattern.findall(context)}
        if not wanted.issubset({_normalize(w) for w in pattern.findall(source)}):
            return 0
        score += 2 * len(wanted)

    participants = set(scene.get("champions", ()))
    mentioned = {
        n
        for n in participants.union(names)
        if n
        and re.search(
            rf"(?<![가-힣]){re.escape(n)}(?=에게|한테|이|가|의|을|를|와|과|은|는|[^가-힣]|$)",
            context,
        )
    }
    if mentioned - participants or rule_problem(context, facts, ""):
        return 0
    score += 3 * len(mentioned)
    if "혼자" in context:
        if "같이 싸운 아군 없음" not in known:
            return 0
        score += 1
    if "라인전" in context:
        if (
            re.search(r"라인전[이은]?\s*(끝|이후|종료)", context)
            and "라인전 중" in known
        ):
            return 0
        if "라인전 중" in context and "라인전은 이미 끝난" in known:
            return 0
    topics = {re.sub(r"\s+", "", t.upper()) for t in TOPIC.findall(context)}
    if not topics.issubset(
        {re.sub(r"\s+", "", t.upper()) for t in TOPIC.findall(known)}
    ):
        return 0
    return score + len(topics)


def pick_lessons(
    scene: Mapping[str, Any],
    champion: str,
    lessons: Sequence[Mapping[str, Any]],
    names: Sequence[str] = (),
) -> list[Mapping[str, Any]]:
    """다른 챔피언 전용 조언은 빼고, 당시 장면 설명으로 관련성을 확인한다."""
    ranked = []
    for x in lessons:
        who = x["who"].strip()
        if who and who not in (champion, "공통", "전체"):
            continue
        context = f"{x['when']} {x['title']}".strip()
        score = _relevance(scene, context, names)
        if score:
            ranked.append((score + 2 * (who == champion), x))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [x for _, x in ranked[:MAX_LESSONS]]


def pick_principles(
    scene: Mapping[str, Any],
    champion: str,
    principles: Sequence[Mapping[str, Any]],
    names: Sequence[str] = (),
) -> list[Mapping[str, Any]]:
    """판단 기준은 상황만 검색한다. 점수가 같으면 입력 순서(최신순)를 유지한다."""
    ranked = [
        (_relevance(scene, x["situation"], [champion, *names]), x) for x in principles
    ]
    ranked.sort(key=lambda pair: -pair[0])
    return [x for score, x in ranked if score][:MAX_PRINCIPLES]


def principle_text(x: Mapping[str, Any]) -> str:
    why = f" / 이유: {x['reason']}" if x.get("reason") else ""
    return f"상황: {x['situation']} / 판단: {x['judgment']}{why}"


def lesson_text(x: Mapping[str, Any]) -> str:
    said = [f"예전 장면: {x['who']}, {x['when']}", f"그때 앱의 조언: {x['do']}"]
    if x.get("verdict") in ("bad", "unsure"):
        said.append(
            "코치 판정: " + ("틀린 조언" if x["verdict"] == "bad" else "애매한 조언")
        )
    if x.get("edited"):
        said.append(f"코치가 고친 조언: {x['edited']}")
    if x.get("lesson"):
        said.append(f"코치의 설명: {x['lesson']}")
    return "\n  ".join(said)


def _schema(
    facts: Sequence[str], lessons: Sequence[str], principles: Sequence[str]
) -> dict[str, Any]:
    ids = {"type": "array", "items": {"type": "string", "enum": list(facts)}}
    fields: dict[str, Any] = {
        **({"lesson_use": {"type": "string"}} if lessons or principles else {}),
        "why": {"type": "string"},
        "advice": {"type": "string"},
        "fact_ids": {**ids, "minItems": 1},
    }
    for name, known in (("lesson_ids", lessons), ("principle_ids", principles)):
        if known:
            items = {"type": "string", "enum": list(known)}
            fields[name] = {"type": "array", "items": items}
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


def check(
    raw: str,
    scene: Mapping[str, Any],
    names: Sequence[str],
    lessons: Sequence[str],
    earlier: Sequence[str] = (),
    principles: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    principles = principles or {}
    try:
        answer = json.loads(raw)
        why, advice = answer["why"].strip(), answer["advice"].strip()
        facts = list(dict.fromkeys(answer["fact_ids"]))
        used = list(dict.fromkeys(answer.get("lesson_ids") or []))
        rules = list(dict.fromkeys(answer.get("principle_ids") or []))
        if not facts or set(facts) - set(scene["facts"]) or set(used) - set(lessons):
            raise ValueError
        # 따랐다고 밝힌 판단 기준의 숫자와 아이템은 행동(advice)에만 쓸 수 있다
        taught = " ".join(principles[k] for k in rules)
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}, ["json"]
    text = why + " " + advice
    cited = [scene["facts"][key] for key in facts]
    actions = [
        principles[k].partition(" / 판단: ")[2].split(" / 이유: ")[0] for k in rules
    ]
    problems = []
    if not MIN_CHARS <= len(advice) <= MAX_CHARS or not why:
        problems.append("length")
    if re.search(r"\b[FLP]\d+", text):
        problems.append("ids")
    elif not supported(why, cited) or not supported(advice, cited + actions):
        problems.append("number")
    if any(rule_problem(principles[k], cited, advice) for k in rules):
        problems.append("rule")
    if any(place not in " ".join(cited) for place in PLACES.findall(why)):
        problems.append("place")
    if any(n in text and n not in scene["champions"] for n in names):
        problems.append("champion")
    if any(n in why or (n in advice and n not in taught) for n in scene["other_items"]):
        problems.append("item")
    if NOT_KOREAN.search(text):
        problems.append("not_korean")
    # 앞으로 할 행동에는 "체력이 충분할 때"라고 쓸 수 있다. 일어난 일로 말하는 것만 막는다
    if UNSEEN.search(why) or "원콤" in advice:
        problems.append("unseen")
    if repeated_purchase(advice, earlier) or any(
        SequenceMatcher(None, advice, old).ratio() > 0.75 for old in earlier
    ):
        problems.append("repeat")
    if GUARANTEE.search(text):
        problems.append("guarantee")
    return {
        "why": why,
        "advice": advice,
        "fact_ids": facts,
        "lesson_ids": used,
        "principle_ids": rules,
    }, problems


def coach(
    scene: Mapping[str, Any],
    champion: str,
    names: Sequence[str],
    lessons: Sequence[Mapping[str, Any]],
    llm: LLMClient,
    earlier: Sequence[str] = (),
    principles: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any] | None:
    """조언 하나. 검사를 두 번 통과하지 못하면 None. 모델이 꺼져 있으면 LLMError."""
    picked = {f"L{i}": x for i, x in enumerate(lessons, 1)}
    rules = {f"P{i}": x for i, x in enumerate(principles, 1)}
    told = {k: principle_text(x) for k, x in rules.items()}
    ask = [f"조언받을 선수: {champion}", "사실:"]
    ask += [f"{k}: {v}" for k, v in scene["facts"].items()]
    if told:
        ask += ["", "판단 기준:"] + [f"{k}: {v}" for k, v in told.items()]
    if picked:
        ask += ["", "가르침:"] + [f"{k}: {lesson_text(x)}" for k, x in picked.items()]
    if earlier:
        ask += ["", "이미 한 조언:", *(f"- {x}" for x in earlier[-6:])]
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n".join(ask)},
    ]
    schema = _schema(list(scene["facts"]), list(picked), list(rules))
    for _ in range(MAX_ATTEMPTS):
        raw = llm.generate(messages, schema)
        answer, problems = check(raw, scene, names, list(picked), earlier, told)
        if not problems:
            return {
                **answer,
                "lesson_ids": [picked[k]["id"] for k in answer["lesson_ids"]],
                "principle_ids": [rules[k]["id"] for k in answer["principle_ids"]],
            }
        messages += [
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": "고칠 점: "
                + ". ".join(HINTS[p] for p in problems)
                + ". 전체를 다시 답해.",
            },
        ]
    return None

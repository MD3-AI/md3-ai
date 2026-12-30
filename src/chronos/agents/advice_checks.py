"""한국어 조언에서 명시적으로 확인할 수 있는 주장만 검사한다."""

import re
from collections.abc import Sequence

NUMBER = re.compile(r"\d+(?:\.\d+)?")
SIDE = re.compile(r"(아군|우리\s*팀|적군?|상대(?:팀)?)(?:이|가|은|는)?\s*$")
GOLD = re.compile(r"골드(?:가|는|를|로|:)?\s*(?:최소\s*)?$")
DAMAGE = re.compile(r"(?:피해(?:량)?|데미지|대미지)(?:가|는|를|을|:)?\s*$")
THRESHOLD = re.compile(
    r"(?:골드(?:가|는|를)?\s*(\d+)|(\d+)\s*골드)\s*(이상|초과|이하|미만)"
)
PLACES = re.compile(r"강가|수풀|부쉬|바론 둥지|용 둥지|정글 입구")


def quantities(text: str):
    """값, 단위, 하한 여부. 사망 장면에서 피해 비율과 피해량을 분리한다."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    for match in NUMBER.finditer(text):
        left = text[: match.start()].rstrip()
        right = text[match.end() :].lstrip()
        unit = ""
        if right.startswith(("%", "퍼센트")):
            unit = "%"
        elif right.startswith("명"):
            side = SIDE.search(left)
            unit = "명"
            if side:
                unit = "아군명" if side[1].startswith(("아군", "우리")) else "적명"
        elif right.startswith("골드") or GOLD.search(left):
            unit = "골드"
        elif DAMAGE.search(left) or re.match(r"(?:의\s*)?(피해|데미지|대미지)", right):
            unit = "피해"
        elif text.startswith("레벨:") or left.endswith("레벨"):
            unit = "레벨"
        elif text.startswith("직전 분 CS:") or left.endswith("CS"):
            unit = "CS"
        elif suffix := re.match(r"초|분|레벨|CS", right):
            unit = suffix[0]
        lower = left.endswith("최소") or bool(
            re.match(r"(?:골드(?:가|는|를)?\s*)?이상", right)
        )
        yield match[0], unit, lower


def supported(text: str, sources: Sequence[str]) -> bool:
    known = {q for source in sources for q in quantities(source)}
    return all(q in known for q in quantities(text))


def rule_problem(rule: str, facts: Sequence[str], advice: str) -> bool:
    situation, _, judgment = rule.partition(" / 판단: ")
    judgment = judgment.split(" / 이유: ")[0]
    for match in THRESHOLD.finditer(situation.replace(",", "")):
        limit = int(match[1] or match[2])
        op = match[3]
        values = [
            (float(v), low) for f in facts for v, u, low in quantities(f) if u == "골드"
        ]
        if not any(
            {
                "이상": v >= limit,
                "초과": v > limit,
                "이하": not low and v <= limit,
                "미만": not low and v < limit,
            }[op]
            for v, low in values
        ):
            return True
    if re.search(r"합류.*기다", judgment) and "기다리지" not in judgment:
        return bool(
            re.search(
                r"기다리지\s*마|혼자\s*(먼저\s*)?(진입|들어가)(하세요|세요|해요)",
                advice,
            )
        )
    return False


def repeated_purchase(advice: str, earlier: Sequence[str]) -> bool:
    def purchase(text):
        return bool(re.search(r"구매|갖추|장비|사세요|사고", text))

    if not purchase(advice):
        return False
    topics = ("마법 저항력", "방어력", "공격 속도", "이동 속도", "주문력")
    return any(
        topic in advice and any(topic in old and purchase(old) for old in earlier)
        for topic in topics
    )

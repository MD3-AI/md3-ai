"""경기 분석 조언을 사람이 채점할 항목으로 펴고 결과를 집계한다."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from chronos.storage.database import data_id

GROUPS = {
    "lanes": "라인전",
    "jungle": "정글 동선",
    "objectives": "오브젝트",
    "economy": "골드·아이템",
}


def flatten(review: Mapping[str, Any]) -> list[dict[str, Any]]:
    """조언마다 한 항목. ID는 조언 내용으로 만들어 문장이 바뀌면 다시 채점하게 한다."""
    items: dict[str, dict[str, Any]] = {}

    def add(side, group, title, at_ms, advice):
        for a in advice:
            text = {k: a[k] for k in ("kind", "who", "when", "do")}
            key = data_id("advice", review["match_id"], side, *text.values())
            if key in items:  # 라인전 화면은 교전의 조언을 다시 보여 준다
                continue
            clips = a.get("clips") or []
            items[key] = {
                "id": key,
                "side": side,
                "group": group,
                "title": title,
                "at_ms": at_ms if at_ms is not None else clips[0][0] if clips else None,
                **text,
                "clips": clips,
            }

    for side in ("blue", "red"):
        for fight in review["fights"]:
            v = fight[side]
            title = f"{fight['place']} · {v['title']}"
            add(side, "교전", title, fight["start_ms"], v["advice"])
        for name, label in GROUPS.items():
            cards = review["phases"][side].get(name) or []
            for v in [cards] if isinstance(cards, dict) else cards:
                add(side, label, v["title"], None, v["advice"])
    return sorted(
        items.values(), key=lambda i: (i["at_ms"] is None, i["at_ms"] or 0, i["id"])
    )


def summarize(grades: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """'확인 못 함'은 맞음 비율에서 뺀다. 판정 없이 문장만 고친 항목은 따로 센다."""
    empty = {"good": 0, "unsure": 0, "bad": 0, "unseen": 0, "edited": 0, "lessons": 0}
    total, kinds, reasons = dict(empty), {}, {}
    for g in grades:
        row = kinds.setdefault(g["original"]["kind"], dict(empty))
        for counts in (total, row):
            if g["verdict"]:
                counts[g["verdict"]] += 1
            counts["edited"] += bool(g["edited"])
            counts["lessons"] += bool(g.get("lesson") or g.get("interview"))
        for reason in g["reasons"]:
            reasons[reason] = reasons.get(reason, 0) + 1
    for counts in (total, *kinds.values()):
        judged = counts["good"] + counts["unsure"] + counts["bad"]
        counts["judged"] = judged
        counts["good_rate"] = round(counts["good"] / judged, 3) if judged else None
    return {"total": total, "kinds": kinds, "reasons": reasons}

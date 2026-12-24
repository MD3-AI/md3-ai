"""코칭 정답표: 빈 양식 만들기, 두 사람 비교, 분석 결과 채점.

- 빈 양식에는 장면 위치만 넣는다. AI 의 숫자나 조언을 보여 주면 답이 끌려가기 때문이다.
- 녹화(경기) 하나는 tune(규칙 조정용)과 test(마지막 평가용) 중 한쪽에만 속한다.
- 비어 있는 칸(None)은 "아직 안 적음"이다. 화면에서 셀 수 없으면 unclear 에 칸 이름을 적는다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

FORMAT = "coach-label-0.1"
ActionName = Literal["disengage", "wait_for_allies", "keep_distance"]
Count = Annotated[int, Field(strict=True, ge=0, le=5)]
COUNTS = {
    "ally_count": "screen_ally_count",
    "enemy_count": "screen_enemy_count",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SceneLabel(Strict):
    scene_id: str
    decision_ms: int
    decision_video_ms: int | None
    ally_count: Count | None = None  # 화면에 보인 아군, 본인 포함
    enemy_count: Count | None = None
    unclear: list[Literal["ally_count", "enemy_count"]] = Field(default_factory=list)
    should_hold: StrictBool | None = None  # 이 정보로는 조언하지 않는 것이 맞는가
    good_actions: list[ActionName] = Field(default_factory=list)
    bad_actions: list[ActionName] = Field(default_factory=list)
    note: str = ""

    @model_validator(mode="after")
    def check(self) -> Self:
        if set(self.good_actions) & set(self.bad_actions):
            raise ValueError("같은 행동이 good 과 bad 에 모두 있음")
        if self.should_hold and self.good_actions:
            raise ValueError("보류가 정답이면 good_actions 를 비운다")
        if self.should_hold is False and not self.good_actions:
            raise ValueError("조언이 필요하면 good_actions 를 하나 이상 적는다")
        for name in self.unclear:
            if getattr(self, name) is not None:
                raise ValueError(f"{name}: 숫자와 unclear 를 함께 쓸 수 없음")
        return self

    @property
    def done(self) -> bool:
        return self.should_hold is not None and all(
            getattr(self, name) is not None or name in self.unclear for name in COUNTS
        )


class LabelSheet(Strict):
    format: Literal["coach-label-0.1"] = FORMAT
    session_id: str
    split: Literal["tune", "test"]
    annotator: Annotated[str, Field(min_length=1)]
    scenes: list[SceneLabel]

    @model_validator(mode="after")
    def check(self) -> Self:
        ids = [s.scene_id for s in self.scenes]
        if len(ids) != len(set(ids)):
            raise ValueError("장면이 중복됨")
        return self


def blank_sheet(result: dict[str, Any], split: str, annotator: str) -> LabelSheet:
    """분석 결과에서 장면 위치만 옮긴다."""
    return LabelSheet(
        session_id=result["session_id"],
        split=split,
        annotator=annotator,
        scenes=[
            SceneLabel(
                scene_id=s["scene"]["scene_id"],
                decision_ms=s["scene"]["decision_ms"],
                decision_video_ms=s["decision_video_ms"],
            )
            for s in result["scenes"]
        ],
    )


def check_split(sheets: Iterable[LabelSheet]) -> None:
    seen: dict[str, str] = {}
    for sheet in sheets:
        if seen.setdefault(sheet.session_id, sheet.split) != sheet.split:
            raise ValueError(
                f"{sheet.session_id}: 같은 경기가 tune 과 test 에 모두 있음"
            )


def _rate(hit: int, total: int) -> float | None:
    return round(hit / total, 3) if total else None


def kappa(pairs: Sequence[tuple[bool, bool]]) -> float | None:
    """우연히 맞을 몫을 뺀 일치도. 두 사람이 모두 한 답만 썼으면 계산할 수 없다."""
    n = len(pairs)
    if not n:
        return None
    a, b = (sum(p[i] for p in pairs) / n for i in (0, 1))
    chance = a * b + (1 - a) * (1 - b)
    if chance == 1:
        return None
    same = sum(x == y for x, y in pairs) / n
    return round((same - chance) / (1 - chance), 3)


def compare(first: LabelSheet, second: LabelSheet) -> dict[str, Any]:
    """두 사람이 따로 적은 답의 일치. 어긋난 장면은 이야기해서 기준을 맞춘다."""
    if (first.session_id, first.split) != (second.session_id, second.split):
        raise ValueError("서로 다른 경기 또는 나누기의 정답표")
    if first.annotator == second.annotator:
        raise ValueError("같은 사람이 적은 정답표")
    other = {s.scene_id: s for s in second.scenes if s.done}
    both = [
        (s, other[s.scene_id]) for s in first.scenes if s.done and s.scene_id in other
    ]
    return {
        "scenes": len(both),
        "hold_kappa": kappa([(a.should_hold, b.should_hold) for a, b in both]),
        **{
            f"{name}_same": _rate(
                sum(getattr(a, name) == getattr(b, name) for a, b in both), len(both)
            )
            for name in COUNTS
        },
        "disagree": [
            a.scene_id
            for a, b in both
            if a.should_hold != b.should_hold
            or set(a.good_actions) & set(b.bad_actions)
            or set(b.good_actions) & set(a.bad_actions)
            or any(getattr(a, n) != getattr(b, n) for n in COUNTS)
        ],
    }


def score(pairs: Iterable[tuple[dict[str, Any], LabelSheet]]) -> dict[str, Any]:
    """(분석 결과, 정답표) 묶음 채점. 장면이 어긋나면 조용히 빼지 않고 센다."""
    counts = {name: [0, 0, 0] for name in COUNTS}  # 맞음, 답한 수, 못 잰 수
    done = unlabeled = missing = 0
    held = hold_right = hold_missed = needless = 0
    advice = first_good = any_bad = first_bad = 0
    for result, sheet in pairs:
        if result["session_id"] != sheet.session_id:
            raise ValueError("분석 결과와 정답표의 경기가 다름")
        outputs = {s["scene"]["scene_id"]: s for s in result["scenes"]}
        for label in sheet.scenes:
            if not label.done:
                unlabeled += 1
                continue
            out = outputs.get(label.scene_id)
            if out is None:
                missing += 1
                continue
            done += 1
            for name, feature in COUNTS.items():
                truth = getattr(label, name)
                if truth is None:
                    continue
                got = out["features"]["features"][feature]
                if got is None:
                    counts[name][2] += 1
                else:
                    counts[name][1] += 1
                    counts[name][0] += got == truth
            actions = [c["action"] for c in out["card"]["choices"]]
            if not actions:
                held += 1
                hold_right += label.should_hold
                needless += not label.should_hold
            elif label.should_hold:
                hold_missed += 1
            else:
                advice += 1
                first_good += actions[0] in label.good_actions
                first_bad += actions[0] in label.bad_actions
                any_bad += bool(set(actions) & set(label.bad_actions))
    return {
        "scored": done,
        "unlabeled": unlabeled,
        "missing_in_result": missing,
        "hold_rate": _rate(held, done),
        "hold_correct": hold_right,
        "hold_needless": needless,  # 조언해야 했는데 보류
        "advice_should_hold": hold_missed,  # 보류해야 했는데 조언
        "advice_scenes": advice,
        "first_choice_good": _rate(first_good, advice),
        "first_choice_bad": _rate(first_bad, advice),
        "any_choice_bad": _rate(any_bad, advice),
        "counts": {
            name: {"exact": _rate(hit, n), "answered": n, "not_measured": none}
            for name, (hit, n, none) in counts.items()
        },
    }

"""로컬 LLM 의 선택 방식 비교. 한쪽이 상황과 모순되는 합성 문제로 정답률·보류율을 잰다.

문제는 개발자가 직접 만든 통제용이며 실제 코칭 품질을 뜻하지 않는다.
- pick: 두 순서로 물어 답이 같을 때만 채택 (현재 서비스와 같은 방식)
- score: 선택지를 하나씩 따로 1~5점으로 채점. 동점이면 보류
- pick_think: pick 과 같지만 모델의 사고 과정을 켠다
"""

import argparse
import json
from collections import Counter
from statistics import median
from time import perf_counter
from urllib.request import ProxyHandler, Request, build_opener

URL = "http://127.0.0.1:11434/api/generate"

# (상황, 맞는 행동, 상황과 모순되는 행동)
CASES = [
    ("화면에 적 3명, 아군은 나 혼자. 가까운 아군 두 명이 이쪽으로 오는 중", "아군 합류를 기다린다", "혼자 먼저 진입한다"),
    ("화면에 적 3명, 아군은 나 혼자. 살아 있는 아군이 없음", "안전한 쪽으로 빠진다", "아군 합류를 기다린다"),
    ("내 체력 15%, 적 2명이 바로 앞. 뒤쪽 퇴로가 열려 있음", "뒤로 빠진다", "가까이 붙어 계속 때린다"),
    ("내 체력 20%, 원거리 챔피언이고 앞에 아군 탱커가 버티는 중", "사거리 끝에서 거리를 두고 돕는다", "탱커보다 앞으로 나간다"),
    ("퇴로가 막혀 있고 바로 옆에 아군 포탑이 있음", "포탑 쪽으로 붙는다", "막힌 퇴로로 도망친다"),
    ("4초 사이 체력이 60%p 줄었고 적의 다음 공격이 오고 있음", "공격 범위에서 벗어난다", "제자리에서 상황을 지켜본다"),
    ("오브젝트까지 90초 남음. 체력 25%이고 주변에 적이 없음", "귀환해서 회복하고 돌아온다", "체력이 낮은 채로 오브젝트 앞에서 기다린다"),
    ("오브젝트 교전이 5초 안에 시작됨. 체력 90%", "아군과 함께 자리를 잡는다", "귀환한다"),
    ("화면에 적 1명, 아군 4명. 적 체력이 매우 낮음", "아군과 함께 마무리한다", "모두 물러난다"),
    ("적을 마지막으로 본 지 30초 지났고 앞 수풀에 시야가 없음", "시야를 확보한 뒤 움직인다", "수풀로 바로 들어간다"),
    ("이동기가 재사용 대기 중이고 적 4명이 다가옴", "미리 뒤로 물러난다", "이동기로 뛰어들어 싸운다"),
    ("아군 네 명이 이미 물러났고 나만 앞에 남음. 적 5명", "아군 쪽으로 물러난다", "혼자 남아 싸운다"),
]  # fmt: skip


def ask(model, prompt, schema, think=False):
    body = {
        "model": model, "stream": False, "think": think, "format": schema,
        "prompt": prompt, "keep_alive": "2m",
        "options": {"temperature": 0, "num_predict": 1500 if think else 60},
    }  # fmt: skip
    req = Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with build_opener(ProxyHandler({})).open(req, timeout=75) as r:
        data = json.load(r)
    if data.get("done_reason") == "length":
        raise ValueError("incomplete")
    return json.loads(data["response"])


def schema(name, values, kind):
    return {
        "type": "object",
        "properties": {name: {"type": kind, "enum": values}},
        "required": [name],
    }


def pick(model, situation, options, think=False):
    answers = []
    for order in (options, options[::-1]):
        listing = "\n".join(f"{k}. {v}" for k, v in zip("AB", order, strict=True))
        got = ask(
            model,
            f"당신은 리그 오브 레전드 복기 코치입니다. 상황에 더 맞는 행동 하나를 고르세요. 순서는 무작위입니다.\n상황: {situation}\n{listing}",
            schema("choice", ["A", "B"], "string"),
            think,
        )
        answers.append(order["AB".index(got["choice"])])
    return answers[0] if answers[0] == answers[1] else None


def score(model, situation, options):
    points = [
        ask(
            model,
            "당신은 리그 오브 레전드 복기 코치입니다. 아래 행동이 상황에 얼마나 맞는지 채점하세요. "
            "1은 상황과 모순되거나 위험함, 3은 판단하기 어려움, 5는 상황에 잘 맞고 바로 할 수 있음입니다.\n"
            f"상황: {situation}\n행동: {option}",
            schema("score", [1, 2, 3, 4, 5], "integer"),
        )["score"]
        for option in options
    ]
    return None if points[0] == points[1] else options[points.index(max(points))]


METHODS = {
    "pick": pick,
    "score": score,
    "pick_think": lambda m, s, o: pick(m, s, o, think=True),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--methods", nargs="+", choices=METHODS, default=list(METHODS))
    args = ap.parse_args()
    ask(args.model, "1", schema("score", [1], "integer"))  # 모델을 메모리에 올린다
    for name in args.methods:
        tally, times, missed = Counter(), [], []
        for n, (situation, good, bad) in enumerate(CASES):
            options = [good, bad] if n % 2 else [bad, good]
            started = perf_counter()
            try:
                got = METHODS[name](args.model, situation, options)
                kind = "held" if got is None else "right" if got == good else "wrong"
            except (KeyError, ValueError, OSError) as exc:
                kind = f"error:{type(exc).__name__}"
            times.append(perf_counter() - started)
            tally[kind] += 1
            if kind != "right":
                missed.append([n, kind])
        print(
            json.dumps(
                {"method": name, "cases": len(CASES), **tally,
                 "median_s": round(median(times), 2), "missed": missed},
            ),
            flush=True,
        )  # fmt: skip


if __name__ == "__main__":
    main()

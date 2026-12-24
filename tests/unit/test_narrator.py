"""언어 모델이 엉뚱한 답을 해도 사용자에게 닿지 않는지. 실제 모델은 부르지 않는다."""

import json

import httpx2
import pytest

from chronos.agents import narrator
from chronos.agents.coach import Choice, CoachingCard
from chronos.agents.llm import LLMError, OllamaClient, client_from_env
from chronos.agents.narrator import SYSTEM, narrate

WAIT, LEAVE = "wait_for_allies", "disengage"
GOOD = {
    WAIT: "아군이 곧 올 수 있다면 기다려 볼 수 있어요. 대신 오브젝트를 내줄 수 있어요.",
    LEAVE: "안전한 퇴로가 있다면 빠질 수 있어요. 대신 주변 자원을 포기해야 해요.",
}


class FakeLLM:
    model = "fake"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def generate(self, messages, schema):
        self.calls.append(json.loads(json.dumps(messages)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)


def _card(mode="compare"):
    choices = [
        Choice(
            action=a, title=t, conditions=["조건"], benefit="위험을 줄일 가능성",
            tradeoffs=["자원 포기"], confidence="medium", evidence_ids=["ev_01"],
        )
        for a, t in (("wait_for_allies", "기다리기"), ("disengage", "빠지기"))
    ]  # fmt: skip
    return CoachingCard(
        scene_id="s1", decision_ms=1000, location="강가", participants=[2], mode=mode,
        message="고정 문장", choices=choices if mode == "compare" else [],
    )  # fmt: skip


def test_valid_answer_is_used_but_facts_come_from_the_card():
    llm = FakeLLM(GOOD)
    r = narrate(_card(), llm)
    assert r.source == "llm" and r.summary == "고정 문장"
    assert {c.action: c.explanation for c in r.choices} == GOOD
    assert all(c.evidence_ids == ["ev_01"] for c in r.choices)
    assert (r.model, r.attempts, r.warning, r.violations) == ("fake", 1, None, [])
    assert r.prompt_version and llm.calls[0][0]["content"] == SYSTEM


TAIL = " 대신 주변 자원을 포기해야 할 수 있어요."


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ("JSON 아님", "answer:json"),
        ("[]", "answer:json"),
        ({**GOOD, WAIT: 3}, "answer:json"),
        ({**GOOD, "win_rate": "높음"}, "answer:actions"),
        ({**GOOD, "evidence_ids": "ev_99"}, "answer:actions"),
        ({WAIT: GOOD[WAIT]}, "answer:actions"),
        ({"attack": GOOD[WAIT], LEAVE: GOOD[LEAVE]}, "answer:actions"),
        ({**GOOD, WAIT: "아군 합류 기다리기"}, f"{WAIT}:length"),
        ({**GOOD, WAIT: "가" * 301}, f"{WAIT}:length"),
        ({**GOOD, WAIT: "적이 4명이라 기다리면 좋아요." + TAIL}, f"{WAIT}:number"),
        ({**GOOD, WAIT: "적이 네 명이라 기다리면 좋아요." + TAIL}, f"{WAIT}:number"),
        ({**GOOD, WAIT: "이렇게 하면 승률이 올라가요." + TAIL}, f"{WAIT}:probability"),
        ({**GOOD, WAIT: "무조건 기다려야 해요." + TAIL}, f"{WAIT}:guarantee"),
        ({**GOOD, WAIT: "기다리는 것이 정답이에요." + TAIL}, f"{WAIT}:single_answer"),
        ({**GOOD, WAIT: "결국 전멸한 장면이에요." + TAIL}, f"{WAIT}:outcome"),
        ({**GOOD, WAIT: "들어간 것은 큰 실수예요." + TAIL}, f"{WAIT}:blame"),
        ({**GOOD, WAIT: "아군을 等待 하면 좋아요." + TAIL}, f"{WAIT}:not_korean"),
        (
            {**GOOD, WAIT: "{'행동': '아군 합류 기다리기', '조건': ['아군']}"},
            f"{WAIT}:copied_input",
        ),
    ],
)
def test_bad_answers_are_retried_once_then_replaced(answer, code):
    llm = FakeLLM(answer, answer)
    r = narrate(_card(), llm)
    assert code in r.violations
    assert (r.source, r.warning) == ("template", "llm_rejected")
    assert r.choices[0].explanation == "기다리기: 위험을 줄일 가능성. 부담은 자원 포기."
    assert len(llm.calls) == r.attempts == 2


def test_second_answer_can_recover_and_sees_the_reason():
    llm = FakeLLM({**GOOD, WAIT: "짧아요"}, GOOD)
    r = narrate(_card(), llm)
    assert (r.source, r.attempts, r.warning) == ("llm", 2, None)
    assert "두 문장으로" in llm.calls[1][-1]["content"]


def test_every_violation_has_a_hint():
    assert {*narrator._BANNED, "json", "actions", "length"} == set(narrator._HINTS)


def test_dead_model_is_not_retried():
    llm = FakeLLM(LLMError("ConnectError"))
    r = narrate(_card(), llm)
    assert (r.source, r.attempts) == ("template", 1)
    assert r.warning == "llm_failed:ConnectError"


def test_held_scene_never_reaches_model():
    llm = FakeLLM()
    assert narrate(_card("hold"), llm).source == "template"
    assert llm.calls == []


def test_model_input_has_no_numbers_participants_or_time():
    llm = FakeLLM(GOOD)
    narrate(_card(), llm)
    brief = llm.calls[0][1]["content"]
    assert set(json.loads(brief)) == {WAIT, LEAVE}
    assert "ev_01" not in brief and "s1" not in brief and "1000" not in brief


@pytest.mark.parametrize(
    "url",
    ["http://example.com:11434", "https://127.0.0.1", "http://192.168.0.5:11434",
     "http://127.0.0.1.example.com"],
)  # fmt: skip
def test_only_this_pc_is_allowed(url):
    with pytest.raises(ValueError):
        OllamaClient("m", url)


def test_ollama_request_and_failures():
    sent = []

    def ok(request):
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json={"message": {"content": "{}"}})

    client = OllamaClient("m", transport=httpx2.MockTransport(ok))
    assert client.generate([{"role": "user", "content": "x"}], {"type": "object"}) == "{}"  # fmt: skip
    assert sent[0]["format"] == {"type": "object"} and sent[0]["stream"] is False
    assert sent[0]["options"]["temperature"] == 0

    for response in (
        httpx2.Response(404, json={"error": "model not found"}),
        httpx2.Response(200, text="깨진 응답"),
        httpx2.Response(200, json={"message": {}}),
    ):
        bad = OllamaClient("m", transport=httpx2.MockTransport(lambda _, r=response: r))
        with pytest.raises(LLMError):
            bad.generate([], {})


def test_environment_selects_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "template")
    assert client_from_env() is None
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "llama3.2")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    assert client_from_env().model == "llama3.2"
    monkeypatch.setenv("LLM_PROVIDER", "somewhere")
    with pytest.raises(ValueError):
        client_from_env()

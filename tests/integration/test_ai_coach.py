"""가르친 내용을 읽는 AI 조언. 가짜 모델과 합성 경기만 쓴다."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from chronos.agents import scene_questions
from chronos.agents.llm import LLMError
from chronos.agents.scene_coach import check, pick_lessons, pick_principles
from chronos.analysis.death_facts import death_scenes
from chronos.analysis.economy import Item
from chronos.analysis.fights import MatchView
from chronos.api import ai_coach, grading
from chronos.api.main import create_app

ITEMS = {1: Item("큰 지팡이", 3000), 2: Item("마법 망토", 900, magic=40)}


def view():
    who = (("Ahri", 100, "MIDDLE"), ("Zed", 200, "MIDDLE"), ("Lux", 200, "UTILITY"))
    hit = {"participantId": 2, "spellSlot": 0, "basic": False, "physicalDamage": 0, "magicDamage": 90, "trueDamage": 0}  # fmt: skip
    kill = {"type": "CHAMPION_KILL", "timestamp": 100_000, "killerId": 2, "victimId": 1, "position": {"x": 7500, "y": 7500}, "victimDamageReceived": [hit]}  # fmt: skip
    late = {"type": "ITEM_PURCHASED", "timestamp": 200_000, "participantId": 1, "itemId": 2}  # fmt: skip
    after = {**kill, "timestamp": 105_000, "victimId": 3, "killerId": 1}
    frame = {"timestamp": 60_000, "participantFrames": {"1": {"currentGold": 700, "minionsKilled": 9}, "2": {"minionsKilled": 20}}, "events": []}  # fmt: skip
    return MatchView(
        {"info": {"participants": [
            {"participantId": i, "teamId": t, "championName": n, "teamPosition": r}
            for i, (n, t, r) in enumerate(who, 1)
        ]}},
        {"info": {"frames": [frame, {"timestamp": 240_000, "events": [kill, after, late]}]}},
        {"Ahri": "아리", "Zed": "제드", "Lux": "럭스"},
    )  # fmt: skip


def answer(
    advice="제드가 들어오면 뒤로 물러나고 마법 저항력 아이템을 먼저 사세요.", **more
):
    return json.dumps(
        {"lesson_use": "", "why": "혼자 싸우다 죽었어요.", "advice": advice, "fact_ids": ["F1"], "lesson_ids": [], **more}
    )  # fmt: skip


class FakeModel:
    model = "fake"

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def generate(self, messages, schema):
        self.asked.append(messages[1]["content"])
        reply = self.answers.pop(0)
        if reply is None:
            raise LLMError("off")
        return reply


def test_facts_stop_at_the_death():
    [scene] = death_scenes(view(), ITEMS, 1)
    text = " ".join(scene["facts"].values())
    assert "미드에서 아리(미드) 사망" in text and "마법 피해" in text
    assert "마법 저항력 아이템: 없음" in text and "최소 700" in text
    assert "아리 9, 제드 20" in text
    assert "럭스" not in text  # 죽은 뒤의 처치와 싸움에 없던 적은 넣지 않는다


@pytest.mark.parametrize(
    "advice, problem",
    [
        ("럭스가 뒤에서 오는 것을 보고 먼저 물러난 다음 다시 싸우세요 꼭이요.", "champion"),
        ("제드보다 레벨이 77 낮으니 뒤로 물러나서 경험치만 받으면서 기다리세요.", "number"),
        ("제드가 원콤 날 수 있으니 뒤로 물러나지 말고 바로 들어가서 싸우세요 꼭이요.", "unseen"),
        ("제드와 싸우기 전에 귀환해서 큰 지팡이를 사고 다시 라인으로 오세요 꼭이요.", "item"),
        ("짧아요", "length"),
        ("제드의 技能을 보고 뒤로 물러난 다음 아군이 올 때까지 기다리세요 꼭이요.", "not_korean"),
    ],
)  # fmt: skip
def test_rejects_claims_without_facts(advice, problem):
    [scene] = death_scenes(view(), ITEMS, 1)
    assert problem in check(answer(advice), scene, ["아리", "제드", "럭스"], [])[1]
    assert not check(answer(), scene, ["아리", "제드", "럭스"], [])[1]
    low = answer(why="체력이 낮아서 죽었어요.")
    assert check(low, scene, [], [])[1] == ["unseen"]
    assert check(answer(fact_ids=["F99"]), scene, [], [])[1] == ["json"]


def test_only_related_champion_lessons():
    [scene] = death_scenes(view(), ITEMS, 1)
    base = {"when": "", "title": "미드"}
    rows = [{"id": "a", "who": "럭스", **base}, {"id": "b", "who": "아리", **base}]
    assert [x["id"] for x in pick_lessons(scene, "아리", rows)] == ["b"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    empty = {"lanes": [], "jungle": None, "objectives": [], "economy": []}
    tip = {"kind": "lane", "who": "아리", "when": "1:40 죽음", "do": "막타만 드세요", "clips": []}  # fmt: skip
    review = {
        "match_id": "KR_1",
        "teams": {"blue": ["아리"], "red": ["제드"]},
        "champions": {"ahri": "아리"},
        "fights": [],
        "phases": {"blue": {**empty, "lanes": [{"title": "미드", "advice": [tip]}]}, "red": empty},
    }  # fmt: skip
    monkeypatch.setattr(grading, "load_review", lambda mid: review)
    monkeypatch.setattr(ai_coach, "load_view", lambda mid: (view(), ITEMS))
    with TestClient(
        create_app(f"sqlite:///{tmp_path / 'a.db'}"), base_url="http://127.0.0.1"
    ) as c:
        yield c


def run(client, monkeypatch, *answers):
    fake = FakeModel(*answers)
    monkeypatch.setattr(ai_coach, "model", lambda: fake)
    assert client.post("/grading/KR_1/ai", json={"champion": "ahri"}).status_code == 202
    for _ in range(300):
        state = client.get("/grading/ai/status").json()
        if state["status"] != "working" and not ai_coach.lock.locked():
            return fake, state
        time.sleep(0.01)
    raise AssertionError(state)


def test_lessons_reach_the_model_and_advice_can_be_graded(client, monkeypatch):
    rule = client.get("/grading/KR_1").json()["items"][0]
    path = f"/grading/KR_1/{rule['id']}"
    client.put(path, json={"lesson": "라인전이 끝난 뒤예요", "note": "비밀 메모"})
    fake, state = run(client, monkeypatch, answer(lesson_ids=["L1"]))
    assert state["status"] == "ready" and "1개 중 1개" in state["message"]
    assert "라인전이 끝난 뒤예요" in fake.asked[0] and "비밀 메모" not in fake.asked[0]
    made = client.get("/grading/KR_1").json()["items"][0]
    assert made["kind"] == "ai" and made["ai"]["lessons"] == ["라인전이 끝난 뒤예요"]
    saved = client.put(f"/grading/KR_1/{made['id']}", json={"verdict": "good"})
    assert saved.status_code == 200


def test_principles_apply_to_any_match_and_can_be_changed(client, monkeypatch):
    url = "/grading/principles"
    body = {"situation": "미드에서 혼자 죽었을 때", "judgment": "8초 기다렸다 큰 지팡이를 사고 간다"}  # fmt: skip
    made = client.post(url, json=body).json()
    advice = "제드와 싸우기 전에 8초 기다렸다가 큰 지팡이를 사고 다시 싸우러 가세요."
    follow = answer(advice, principle_ids=["P1"])
    fake, state = run(client, monkeypatch, follow)
    assert "판단 기준 1개 중 1개" in state["message"]
    assert "P1: 상황: 미드에서 혼자 죽었을 때" in fake.asked[0]
    item = client.get("/grading/KR_1").json()["items"][0]
    assert "8초" in item["ai"]["principles"][0]
    # 따랐다고 밝히지 않으면 기준에만 있는 숫자와 아이템은 쓸 수 없다
    assert run(client, monkeypatch, *[answer(advice)] * 2)[1]["status"] == "error"

    changed = {**body, "judgment": "물러난다", "reason": "아군이 없다"}
    assert client.put(f"{url}/{made['id']}", json=changed).status_code == 200
    [row] = client.get(url).json()
    assert row["judgment"] == "물러난다" and row["reason"] == "아군이 없다"
    assert client.get("/grading/lessons").json()["principles"] == [row]
    assert client.post(url, json={"situation": " ", "judgment": "x"}).status_code == 422
    assert client.delete(f"{url}/{made['id']}").status_code == 204
    assert client.get(url).json() == []
    assert client.put(f"{url}/{made['id']}", json=changed).status_code == 404


def test_similar_principles_come_first():
    [scene] = death_scenes(view(), ITEMS, 1)
    rows = [{"id": str(i), "situation": "바론 앞에서 대치할 때"} for i in range(8)]
    rows.append({"id": "mid", "situation": "미드에서 제드에게 죽었을 때"})
    picked = pick_principles(scene, "아리", rows)
    assert [x["id"] for x in picked] == ["mid"]


def test_bad_answers_are_retried_once_then_dropped(client, monkeypatch):
    assert run(client, monkeypatch, "{", answer())[1]["status"] == "ready"
    fake, state = run(client, monkeypatch, "{", "{", answer())
    assert state["status"] == "error" and len(fake.answers) == 1
    assert "Ollama" in run(client, monkeypatch, None)[1]["message"]
    # 실패해도 이전 결과는 남는다
    assert client.get("/grading/KR_1").json()["items"][0]["kind"] == "ai"
    assert client.post("/grading/KR_1/ai", json={"champion": "lux2"}).status_code == 422


def test_no_padding_when_nothing_is_relevant(client, monkeypatch):
    lessons = [
        {
            "id": "foreign",
            "who": "럭스",
            "when": "바텀",
            "title": "용 싸움",
            "lesson": "럭스 전용",
            "do": "이전 행동",
        },
        {
            "id": "wrong",
            "who": "아리",
            "when": "바텀",
            "title": "바론",
            "lesson": "다른 장소",
            "do": "이전 행동",
        },
    ]
    monkeypatch.setattr(ai_coach, "taught", lambda _: lessons)
    client.post(
        "/grading/principles",
        json={"situation": "미드에서 골드 1500 이상", "judgment": "귀환"},
    )
    fake, state = run(client, monkeypatch, answer())
    assert state["status"] == "ready"
    [prompt] = fake.asked
    assert "가르침:" not in prompt and "판단 기준:" not in prompt
    assert "사실:" in prompt


@pytest.mark.parametrize(
    "situation",
    [
        "미드에서 럭스에게 죽었을 때",
        "미드에서 골드 701 이상",
        "바론 앞에서 대치할 때",
        "사망했을 때",
        "라인전이 끝난 뒤",
    ],
)
def test_exclude_mismatched_context(situation):
    [scene] = death_scenes(view(), ITEMS, 1)
    rows = [{"id": "wrong", "situation": situation}]
    assert not pick_principles(scene, "아리", rows, ["럭스"])


def test_rank_before_limit_and_keep_stable_order():
    [scene] = death_scenes(view(), ITEMS, 1)
    rows = [{"id": str(i), "situation": "미드"} for i in range(7)]
    rows.append({"id": "specific", "situation": "미드에서 제드에게 죽었을 때"})
    rows.append({"id": "gold", "situation": "골드 700 이상"})
    assert [r["id"] for r in pick_principles(scene, "아리", rows)] == [
        "specific",
        "0",
        "1",
        "2",
        "3",
        "4",
    ]
    assert pick_principles(scene, "아리", rows[-1:]) == rows[-1:]
    lessons = [
        {"id": str(i), "who": "아리", "when": "미드", "title": "죽음"} for i in range(8)
    ]
    assert len(pick_lessons(scene, "아리", lessons)) == 6


def test_role_does_not_override_death_location():
    scene = {
        "place": "탑 라인",
        "facts": {"F1": "탑 라인에서 아리(미드) 사망"},
        "champions": ["아리"],
    }
    rows = [{"situation": "미드에서 사망"}, {"situation": "탑에서 사망"}]
    assert pick_principles(scene, "아리", rows) == rows[1:]


def test_interview_reaches_coach_without_private_note(client, monkeypatch):
    tip = client.get("/grading/KR_1").json()["items"][0]
    path = f"/grading/KR_1/{tip['id']}"
    grade = {"verdict": "unsure", "lesson": "기존 설명", "note": "비공개"}
    client.put(path, json=grade).raise_for_status()
    fake = FakeModel('{"focus":"timing"}')
    monkeypatch.setattr(scene_questions, "question_model", lambda: fake)
    question = client.post(path + "/question").json()
    assert "시점" in question["question"] and tip["do"] in question["question"]
    assert "unsure" in fake.asked[0] and "비공개" not in fake.asked[0]
    qa = {**question, "answer": "합류 신호를 확인할 때까지 대기"}
    assert (
        client.put(path, json={**grade, "interview": {**qa, "answer": " "}}).status_code
        == 422
    )
    client.put(path, json={**grade, "interview": qa}).raise_for_status()
    client.put(path, json=grade).raise_for_status()
    assert client.get("/grading/lessons").json()["lessons"][0]["interview"] == qa
    model, state = run(client, monkeypatch, answer(lesson_ids=["L1"]))
    assert state["status"] == "ready"
    assert "비공개" not in model.asked[0]
    assert qa["answer"] in model.asked[0] and "기존 설명" in model.asked[0]


def test_interview_offline_and_no_grade_required(client, monkeypatch):
    tip = client.get("/grading/KR_1").json()["items"][0]
    path = f"/grading/KR_1/{tip['id']}"
    monkeypatch.setattr(scene_questions, "question_model", lambda: FakeModel(None))
    question = client.post(path + "/question").json()
    assert question["source"] == "template"
    assert client.get("/grading/export").json()["grades"] == []
    assert client.post("/grading/KR_1/missing/question").status_code == 404
    qa = {**question, "answer": "막타 직전까지 대기"}
    client.put(path, json={"interview": qa}).raise_for_status()
    assert client.get("/grading/summary").json()["total"]["lessons"] == 1
    assert client.get("/grading/KR_1").json()["items"][0]["grade"]["interview"] == qa
    assert client.put(path, json={"interview": None}).json()["grade"] is None

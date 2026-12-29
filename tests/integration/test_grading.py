import pytest
from fastapi.testclient import TestClient

from chronos.api import grading
from chronos.api.main import create_app
from chronos.evaluation.grading import flatten


def tip(do, kind="skill", who="아리", clips=((1000, 14000),)):
    return {
        "kind": kind,
        "who": who,
        "when": "1:00",
        "do": do,
        "clips": [list(c) for c in clips],
    }


def review(text="Q를 아끼세요"):
    empty = {"lanes": [], "jungle": None, "objectives": [], "economy": []}
    lane = {"title": "아리", "advice": [tip(text), tip("귀환하세요", "lane", clips=())]}
    fight = {
        "start_ms": 11_000,
        "place": "미드",
        "blue": {"title": "손해 본 교전", "advice": [tip(text)]},
        "red": {"title": "좋은 교전", "advice": []},
    }
    return {
        "match_id": "KR_1",
        "teams": {"blue": ["아리"], "red": ["제드"]},
        "champions": {"ahri": "아리"},
        "fights": [fight],
        "phases": {"blue": {**empty, "lanes": [lane]}, "red": empty},
    }


@pytest.fixture
def url(tmp_path):
    return f"sqlite:///{tmp_path / 'grades.db'}"


@pytest.fixture
def client(monkeypatch, url):
    monkeypatch.setattr(grading, "load_review", lambda mid: review())
    with TestClient(create_app(url), base_url="http://127.0.0.1") as app:
        yield app


def test_flatten_skips_repeated_advice_and_keeps_ids_stable():
    items = flatten(review())
    assert [i["do"] for i in items] == ["Q를 아끼세요", "귀환하세요"]
    assert items[0]["group"] == "교전" and items[1]["at_ms"] is None
    assert [i["id"] for i in items] == [i["id"] for i in flatten(review())]
    assert items[0]["id"] != flatten(review("W를 아끼세요"))[0]["id"]


def test_grade_edit_restart_and_clear(client, url):
    first, second = client.get("/grading/KR_1").json()["items"]
    path = f"/grading/KR_1/{first['id']}"
    body = {"verdict": "bad", "reasons": ["fact"], "edited": "  E를 아끼세요 "}
    assert client.put(path, json=body).status_code == 200
    client.put(f"/grading/KR_1/{second['id']}", json={"verdict": "unseen"})
    with TestClient(create_app(url), base_url="http://127.0.0.1") as again:
        grade = again.get("/grading/KR_1").json()["items"][0]["grade"]
    assert grade["edited"] == "E를 아끼세요"
    assert grade["original"]["do"] == "Q를 아끼세요"  # 원래 조언은 보존한다
    total = client.get("/grading/summary").json()["total"]
    assert (total["bad"], total["unseen"], total["judged"]) == (1, 1, 1)
    assert total["good_rate"] == 0 and total["edited"] == 1
    assert len(client.get("/grading/export").json()["grades"]) == 2
    # 원래 문장과 같으면 고친 것이 아니고, 모두 비우면 채점을 지운다
    client.put(path, json={"edited": first["do"]})
    assert client.get("/grading/KR_1").json()["items"][0]["grade"] is None


def test_grades_survive_rule_changes(client, monkeypatch):
    first = client.get("/grading/KR_1").json()["items"][0]
    client.put(f"/grading/KR_1/{first['id']}", json={"verdict": "good"})
    monkeypatch.setattr(grading, "load_review", lambda mid: review("새 문장"))
    data = client.get("/grading/KR_1").json()
    assert data["outdated"] == 1 and all(i["grade"] is None for i in data["items"])
    assert client.get("/grading/summary").json()["total"]["good"] == 1


def test_keeps_lessons_for_ai_apart_from_edits(client):
    first, second = client.get("/grading/KR_1").json()["items"][:2]
    client.put(f"/grading/KR_1/{first['id']}", json={"lesson": " 매혹이 빠졌다 "})
    client.put(f"/grading/KR_1/{second['id']}", json={"verdict": "good", "note": "x"})
    grade = client.get("/grading/KR_1").json()["items"][0]["grade"]
    assert (grade["lesson"], grade["edited"]) == ("매혹이 빠졌다", "")
    assert client.get("/grading/summary").json()["total"]["lessons"] == 1
    rows = client.get("/grading/lessons").json()["lessons"]  # 메모는 넘기지 않는다
    assert len(rows) == 1 and "note" not in rows[0]
    assert rows[0]["lesson"] == "매혹이 빠졌다" and rows[0]["advice"] == first["do"]
    assert rows[0]["scene"]["clips"] == first["clips"]


def test_rejects_unknown_input_and_other_sites(client):
    assert client.get("/grading").status_code == 200
    assert client.get("/grading/EUW_1").status_code == 422
    assert client.put("/grading/KR_1/x", json={"verdict": "good"}).status_code == 404
    assert client.put("/grading/KR_1/x", json={"verdict": "great"}).status_code == 422
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert client.get("/grading/export", headers=headers).status_code == 403


def test_lists_chosen_and_graded_matches(client, monkeypatch, tmp_path):
    picks = tmp_path / "picks.json"
    monkeypatch.setattr(grading, "PICKS", picks)
    assert client.get("/grading/matches").json() == []
    picks.write_text(
        '[{"id": "KR_9", "label": "내 경기", "champion": "zed"}]', encoding="utf-8"
    )
    first = client.get("/grading/KR_1").json()["items"][0]
    client.put(f"/grading/KR_1/{first['id']}", json={"verdict": "good"})
    assert client.get("/grading/matches").json() == [
        {"id": "KR_9", "label": "내 경기", "champion": "zed", "graded": 0},
        {"id": "KR_1", "label": "내가 연 경기", "graded": 1},
    ]

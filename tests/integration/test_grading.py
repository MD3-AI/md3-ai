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


def test_archive_offline_and_independent_answers(client, monkeypatch):
    for mid in ("KR_1", "KR_2"):
        first = client.get(f"/grading/{mid}").json()["items"][0]
        client.put(
            f"/grading/{mid}/{first['id']}", json={"verdict": "unsure"}
        ).raise_for_status()
    monkeypatch.setattr(grading, "load_review", lambda _: pytest.fail("Riot request"))
    monkeypatch.setattr(grading, "footage", lambda _: {"items": []})
    path = "/grading/questions/archive"
    rows = client.get(path).json()["items"]
    assert {i["mid"] for i in rows} == {"KR_1", "KR_2"}
    assert rows[0]["subject"] == "ahri"
    qa = {"question": "판단 기준은?", "answer": "합류 확인", "source": "template"}
    client.put(
        f"/grading/KR_1/{rows[0]['id']}", json={"verdict": "unsure", "interview": qa}
    ).raise_for_status()
    reread = {i["mid"]: i["grade"] for i in client.get(path).json()["items"]}
    assert reread["KR_1"]["interview"] == qa
    assert not reread["KR_2"]["interview"]


def test_local_archive_alignment(client, monkeypatch, tmp_path):
    import json

    from chronos.api import studio

    monkeypatch.setattr(studio, "artifact_root", lambda: tmp_path)
    monkeypatch.setattr(grading, "artifact_root", lambda: tmp_path)
    folder = tmp_path / "recordings" / "rec_test"
    folder.mkdir(parents=True)
    (folder / "video.mp4").touch()
    session = {
        "game": {},
        "status": "completed",
        "capture_mode": "pov_recording",
        "sync": {
            "status": "aligned",
            "game_time_offset_ms": 3000,
            "fit_residual_ms_p95": 30,
        },
        "video": {"duration_ms": 30000},
    }
    (folder / "session.json").write_text(json.dumps(session))
    (folder / "game_events.jsonl").write_text(
        "\n".join(
            json.dumps(
                {
                    "kind": "self_state",
                    "game_time_ms": t,
                    "payload": {"current_health": hp},
                }
            )
            for t, hp in [(19000, 400), (20000, 0), (21000, 0)]
        )
    )
    path = "/grading/questions/archive?recordings=true"
    [item] = client.get(path).json()["items"]
    assert item["videos"][0]["offset_ms"] == -3000
    assert item["clips"] == [[5000, 25000]]
    assert (
        client.put(
            f"/grading/rec_test/{item['id']}", json={"verdict": "unsure"}
        ).status_code
        == 200
    )
    assert client.get("/grading/questions/archive").json()["items"] == []
    session["sync"]["status"] = "warning"
    (folder / "session.json").write_text(json.dumps(session))
    assert client.get(path).json()["items"] == []


def test_action_rating_separate_from_advice(client, url):
    tips = client.get("/grading/KR_1").json()["items"]
    paths = [f"/grading/KR_1/{t['id']}" for t in tips]
    first = {
        "fight": {
            "score": 3,
            "confidence": "medium",
            "rationale": "진입과 후퇴 모두 합리적",
        },
        "vision": {"score": "N/A", "missing": "와드 위치"},
    }
    client.put(paths[0], json={"rubric": first}).raise_for_status()
    client.put(
        paths[1], json={"rubric": {"fight": {"score": "N/A"}}}
    ).raise_for_status()
    summary = client.get("/grading/summary").json()
    assert summary["total"]["judged"] == 0
    assert summary["rubric"] == {
        "fight": {"rated": 1, "na": 1, "average": 3},
        "vision": {"rated": 0, "na": 1, "average": None},
    }
    client.put(paths[0], json={"verdict": "bad"}).raise_for_status()
    client.put(paths[0], json={"rubric": first}).raise_for_status()
    with TestClient(create_app(url), base_url="http://127.0.0.1") as again:
        grade = again.get("/grading/KR_1").json()["items"][0]["grade"]
        assert grade["rubric"]["vision"]["missing"] == "와드 위치"
        assert grade["rubric"]["fight"]["score"] == 3 and grade["verdict"] == "bad"
        assert any(
            g["rubric"] == grade["rubric"]
            for g in again.get("/grading/export").json()["grades"]
        )
        again.put(paths[0], json={"verdict": "bad", "rubric": {}}).raise_for_status()
        assert (
            again.get("/grading/summary").json()["rubric"]["fight"]["average"] is None
        )


@pytest.mark.parametrize(
    "rating",
    [
        {"lane": {"score": 0}},
        {"lane": {"score": 6}},
        {"lane": {"score": True}},
        {"lane": {"score": "3"}},
        {"other": {"score": 4}},
        {"vision": {"score": None}},
        {"skill": {"score": 3, "confidence": "certain"}},
    ],
)
def test_invalid_action_rating(client, rating):
    tip = client.get("/grading/KR_1").json()["items"][0]
    response = client.put(f"/grading/KR_1/{tip['id']}", json={"rubric": rating})
    assert response.status_code == 422

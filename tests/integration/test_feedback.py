"""검수 저장: 원본 보존, 이력, 충돌, 근거 검사."""

import copy
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError

from chronos.api.main import create_app
from chronos.feedback import service
from chronos.feedback.provenance import describe
from chronos.storage.database import feedback_revisions, feedback_selection, reports

FIGHT, BOUNDARY, NO_VIDEO = (
    "fixture_001_s01",
    "fixture_001_s02_boundary",
    "fixture_001_s03",
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    app = create_app(f"sqlite:///{tmp_path / 'review.db'}")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        mid = c.post("/matches", json={"match_id": "fixture_001"}).json()["match_id"]
        c.run = c.post(f"/matches/{mid}/analyses").json()["run_id"]
        yield c


def url(client, scene=FIGHT):
    return f"/analyses/{client.run}/scenes/{scene}/feedback"


def send(client, scene=FIGHT, **body):
    base = {"status": "approved", "expected_revision": 0, "reviewer_id": "reviewer_b"}
    return client.post(url(client, scene), json=base | body)


def fixed(client, scene=FIGHT, **change):
    return copy.deepcopy(client.get(url(client, scene)).json()["original"]) | change


def problems(response):
    assert response.status_code == 422
    return response.json()["detail"]["problems"]


def counts(client):
    with client.app.state.engine.connect() as db:
        return [
            db.scalar(select(func.count()).select_from(t))
            for t in (feedback_revisions, feedback_selection)
        ]


def test_correction_keeps_original_and_history(client):
    before = client.get(f"/analyses/{client.run}").json()["report"]
    report = fixed(client, limitations=["적 정글 위치 미확인"])
    body = {"status": "corrected", "corrected_report": report, "reason": "누락 추가"}
    first = send(client, **body, error_tags=["generic_advice"])
    assert first.status_code == 201
    second = send(client, expected_revision=1, training_opt_in=True)
    assert second.status_code == 201
    data = client.get(url(client)).json()
    new, old = data["revisions"]
    assert (new["revision"], old["revision"]) == (2, 1)
    assert new["feedback_id"] == old["feedback_id"]
    assert old["superseded"] and new["is_active"] and not old["is_active"]
    assert old["corrected_report"] == report
    assert old["original_report_hash"] == data["original_report_hash"]
    assert client.get(f"/analyses/{client.run}").json()["report"] == before
    # 합성 경기는 동의해도 학습에 쓰지 않는다
    assert not new["training_eligible"]
    assert "fixture_only" in new["eligibility_reasons"]


def test_correct_abstention_without_video_can_be_approved(client):
    data = client.get(url(client, NO_VIDEO)).json()
    assert data["provenance"]["hold_category"] == "no_video"
    saved = send(client, NO_VIDEO, error_tags=["correct_abstention"])
    assert saved.status_code == 201
    assert "error_tags:not_an_abstention" in problems(
        send(client, error_tags=["correct_abstention"])
    )


@pytest.mark.parametrize(
    "scene, evidence_id, expected",
    [
        (FIGHT, "made_up", "missing_evidence_id:made_up"),
        (FIGHT, "E1", "missing_evidence_id:E1"),  # 다른 장면의 근거
        (FIGHT, "ev_03", "ev_03:observed_after_decision"),
        (BOUNDARY, "E2", "E2:available_after_decision"),
        (BOUNDARY, "E3", "E3:disallowed_visibility:observer_only"),
    ],
)
def test_rejects_evidence_the_player_did_not_have(client, scene, evidence_id, expected):
    alternatives = fixed(client)["alternatives"]
    alternatives[0]["evidence_ids"] = [evidence_id]
    report = fixed(
        client,
        scene,
        alternatives=alternatives,
        judgment_held=False,
        hold_reason=None,
    )
    body = {"corrected_report": report, "reason": "시험"}
    found = problems(send(client, scene, status="corrected", **body))
    assert f"alternative[0]:{expected}" in found
    assert counts(client) == [0, 0]
    # 초안은 문제를 적어 두고 저장하되 확정된 검수로 치지 않는다
    draft = send(client, scene, status="pending", **body).json()
    assert draft["revisions"][0]["validation_status"] == "failed"
    assert (draft["latest_revision"], draft["active_revision"]) == (1, None)


def test_input_rules(client):
    assert "reason:required" in problems(send(client, status="deferred"))
    assert "error_tags:required" in problems(
        send(client, status="rejected", reason="틀림")
    )
    assert "corrected_report:required" in problems(
        send(client, status="corrected", reason="시험")
    )

    def correct(**change):
        report = fixed(client, **change)
        return problems(
            send(client, status="corrected", reason="시험", corrected_report=report)
        )

    assert correct() == ["corrected_report:unchanged"]
    assert "locked_field:decision_ms" in correct(decision_ms=1)
    held = correct(judgment_held=True, hold_reason="근거 부족")
    assert held == ["report:held_with_alternatives"]
    assert any(p.startswith("schema:") for p in correct(alternatives=[{}]))
    # 학습 가능 여부는 서버만 정한다
    assert send(client, training_eligible=True).status_code == 422
    assert client.get(url(client, "absent")).status_code == 404
    headers = {"Sec-Fetch-Site": "cross-site"}
    assert client.get(url(client), headers=headers).status_code == 403


def test_draft_does_not_replace_confirmed_review(client):
    send(client)
    data = send(client, status="pending", expected_revision=1).json()
    assert (data["latest_revision"], data["active_revision"]) == (2, 1)


def test_conflicts_and_rollback(client, monkeypatch):
    assert send(client).status_code == 201
    assert send(client).status_code == 409
    assert send(client, expected_revision=5).status_code == 409
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda _: send(client, NO_VIDEO).status_code, range(4)))
    assert sorted(codes) == [201, 409, 409, 409]
    assert counts(client) == [2, 2]

    def broken(_):
        raise RuntimeError("시험")

    # 최신 번호를 올린 뒤 이력 저장 전에 실패하면 둘 다 되돌린다
    calls = iter([service.report_hash])
    monkeypatch.setattr(service, "report_hash", broken)
    with pytest.raises(RuntimeError):
        send(client, expected_revision=1)
    monkeypatch.setattr(service, "report_hash", next(calls))
    assert client.get(url(client)).json()["latest_revision"] == 1


def test_history_cannot_be_changed(client):
    send(client)
    for sql in (
        "UPDATE feedback_revisions SET scene_id='x'",
        "DELETE FROM feedback_revisions",
    ):
        with (
            pytest.raises(DatabaseError, match="append-only"),
            client.app.state.engine.begin() as db,
        ):
            db.execute(text(sql))
    with client.app.state.engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(reports)) == 1


def test_queue_filters(client):
    send(client, status="rejected", reason="틀림", error_tags=["factual_error"])

    def find(**query):
        return [
            i["scene_id"] for i in client.get("/feedback", params=query).json()["items"]
        ]

    assert len(find()) == 3 and len(find(limit=2)) == 2
    assert find(status="rejected") == find(tag="factual_error") == [FIGHT]
    assert find(scene_type="objective") == [NO_VIDEO]
    assert set(find(status="pending")) == {BOUNDARY, NO_VIDEO}
    assert find(reviewer="reviewer_a") == find(patch="1.1") == []
    assert find(since="2000-01-01") == [FIGHT] and find(until="2000-01-01") == []
    assert client.get("/feedback", params={"status": "x"}).status_code == 422
    assert client.get("/review").status_code == 200


def test_provenance_separates_rule_model_and_failure(client):
    data = client.get(f"/analyses/{client.run}").json()["provenance"]
    assert [p["output_source"] for p in data] == ["rule"] * 3
    assert [p["model_skipped"] for p in data] == [
        "not_configured",
        "judgment_held",
        "judgment_held",
    ]
    assert [p["hold_category"] for p in data] == [
        None,
        "insufficient_evidence",
        "no_video",
    ]

    def made(**note):
        return describe({"scene_id": "s"}, {"mode": "compare"}, note)

    assert made(source="llm", model="m").output_source == "model"
    dead = made(source="template", warning="llm_failed:ConnectError")
    assert (dead.output_source, dead.fallback_reason) == (
        "fallback",
        "model_unavailable",
    )
    wrong = made(source="template", warning="llm_rejected", violations=["a:number"])
    assert (wrong.fallback_reason, wrong.detail) == ("validation_failed", ["a:number"])
    old = describe({"scene_id": "s"}, {"mode": "compare"}, None)
    assert old.model_skipped == "not_recorded"

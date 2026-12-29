import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from chronos.agents import coach
from chronos.api.main import create_app
from chronos.storage.database import metadata, runs


@pytest.fixture
def db_dir():
    with (
        TemporaryDirectory(prefix="chronos-test-") as folder,
        pytest.MonkeyPatch.context() as env,
    ):
        env.setenv("LOG_DIR", folder)
        yield Path(folder)


def test_reimport_and_reanalysis(db_dir):
    url = f"sqlite:///{db_dir / 'match.db'}"
    with TestClient(create_app(url)) as client:
        assert client.get("/health").json() == {"status": "ok"}
        body = {"match_id": "fixture_001"}
        mid = client.post("/matches", json=body).json()["match_id"]
        assert UUID(mid).version == 5
        assert client.post("/matches", json=body).json()["match_id"] == mid
        assert len(client.get("/matches").json()) == 1
        results = []
        for _ in range(2):
            rid = client.post(f"/matches/{mid}/analyses").json()["run_id"]
            assert UUID(rid).version == 4
            result = client.get(f"/analyses/{rid}").json()
            assert result["status"] == "partial"
            assert result["report"]["is_synthetic_validation"]
            cards = result["coaching"]
            assert [card["mode"] for card in cards] == ["compare", "hold", "hold"]
            assert all(not card["choices"] for card in cards[1:])
            scenes = result["report"]["scenes"]
            assert [card["scene_id"] for card in cards] == [
                scene["scene_id"] for scene in scenes
            ]
            assert [s["judgment_held"] for s in scenes] == [False, True, True]
            assert len(scenes[0]["alternatives"]) == 2
            base = f"/analyses/{rid}/scenes"
            items = client.get(f"{base}/{scenes[0]['scene_id']}/evidence").json()[
                "items"
            ]
            assert [e["id"] for e in items] == ["ev_01"]
            assert items[0]["counts"]["nearby_ally_count"] == 2
            assert items[0]["available_ms"] <= scenes[0]["decision_ms"]
            assert "payload" not in items[0]
            assert (
                client.get(f"{base}/{scenes[1]['scene_id']}/evidence").json()["items"]
                == []
            )
            assert client.get(f"{base}/absent/evidence").status_code == 404
            results.append(scenes)
        assert results[0] == results[1]
        with client.app.state.engine.connect() as db:
            counts = {
                k: db.scalar(select(func.count()).select_from(v))
                for k, v in metadata.tables.items()
            }
        assert counts.pop("evidence") > 0
        assert counts == {
            "matches": 1,
            "participants": 10,
            "events": 3,
            "artifacts": 1,
            "scenes": 3,
            "analysis_runs": 2,
            "features": 6,
            "reports": 2,
            "advice_grades": 0,
            "ai_advice": 0,
            "coach_principles": 0,
            "feedback_revisions": 0,
            "feedback_selection": 0,
        }
    with TestClient(create_app(url)) as client:
        ids = client.get(f"/matches/{mid}").json()["run_ids"]
        assert len(set(ids)) == 2
        assert (
            client.get(f"/analyses/{ids[0]}").json()["report"]["scenes"] == results[0]
        )


def test_reject_unavailable_matches(db_dir):
    with TestClient(create_app(f"sqlite:///{db_dir / 'test.db'}")) as client:
        assert client.post("/matches", json={"match_id": "other"}).status_code == 422
        assert client.post("/matches/unknown/analyses").status_code == 404
        assert client.get("/analyses/unknown").status_code == 404


def test_rollback_on_invalid_evidence(db_dir, monkeypatch):
    with TestClient(create_app(f"sqlite:///{db_dir / 'test.db'}")) as client:
        mid = client.post("/matches", json={"match_id": "fixture_001"}).json()[
            "match_id"
        ]
        # 첫 장면이 저장된 뒤 두 번째 장면에서 실패해도 전체 실행을 롤백한다.
        checks = iter([[], ["invalid"]])
        monkeypatch.setattr(
            coach, "validate_scene_report_evidence", lambda *args: next(checks)
        )
        response = client.post(f"/matches/{mid}/analyses")
        assert response.status_code == 500
        rid = response.json()["detail"]["run_id"]
        failed = client.get(f"/analyses/{rid}").json()
        entry = json.loads(next(db_dir.glob("analysis-*.log")).read_text("utf8"))
        assert entry["error"] == "ValueError" and entry["status"] == "failed"
        assert entry["run_id"] == rid and "invalid" not in str(entry)
        assert failed["stage"] == "analyze" and failed["report"] is None
        with client.app.state.engine.connect() as db:
            assert db.scalar(select(runs.c.data))["status"] == "failed"
            for name in ("features", "evidence", "reports"):
                assert (
                    db.scalar(select(func.count()).select_from(metadata.tables[name]))
                    == 0
                )


def test_relative_paths_ignore_working_directory(db_dir, monkeypatch):
    from chronos import paths
    from chronos.vision import load_vision_calibration

    monkeypatch.chdir(db_dir)
    config = load_vision_calibration("configs/vision/minimap_1080p_default.yaml")
    assert config.frame_width == 1920
    root = db_dir / "다른 사용자" / "project copy"
    monkeypatch.setattr(paths, "ROOT", root)
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./data/chronos.db")
    monkeypatch.setenv("ARTIFACT_ROOT", "./artifacts")
    assert paths.artifact_root() == root / "artifacts"
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 200
        assert (root / "data/chronos.db").is_file()
        assert not (db_dir / "data").exists()


def test_backend_settings(db_dir, monkeypatch):
    from pydantic import ValidationError

    from chronos.api.settings import settings

    config = db_dir / "test.yaml"
    sample = (
        "host: localhost\nport: 9010\ndatabase_url: sqlite:///test.db\nlog_dir: logs"
    )
    config.write_text(sample, encoding="utf8")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///override.db")
    assert settings(config).port == 9010
    assert settings(config).database_url == "sqlite:///override.db"
    config.write_text(sample.replace("9010", "99999"), encoding="utf8")
    with pytest.raises(ValidationError, match="port"):
        settings(config)


def test_evidence_is_checked_at_read_time(db_dir, monkeypatch):
    from chronos.agents import priority
    from chronos.storage.database import evidence

    monkeypatch.setenv("CHRONOS_COACH_MODEL", "test")
    monkeypatch.setattr(priority, "generate", lambda *_: '{"win_rate":100}')
    app = create_app(f"sqlite:///{db_dir / 'audit.db'}")
    with TestClient(app) as client:
        mid = client.post("/matches", json={"match_id": "fixture_001"}).json()[
            "match_id"
        ]
        rid = client.post(f"/matches/{mid}/analyses").json()["run_id"]
        data = client.get(f"/analyses/{rid}").json()
        assert data["coach_runs"][0]["attempts"] == 2
        assert data["coach_runs"][1]["attempts"] == 0
        assert "win_rate" not in json.dumps(data["coaching"])
        sid = data["coaching"][0]["scene_id"]
        with app.state.engine.begin() as db:
            row = next(
                r
                for r in db.execute(select(evidence))
                if r.data["evidence_id"] == "ev_01"
            )
            updated = row.data | {
                "available_at_ms": data["coaching"][0]["decision_ms"] + 1
            }
            db.execute(
                evidence.update()
                .where(evidence.c.evidence_id == row.evidence_id)
                .values(data=updated)
            )
        response = client.get(f"/analyses/{rid}/scenes/{sid}/evidence")
        assert response.status_code == 409


def test_duplicate_run_is_blocked_until_completion(db_dir, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from chronos.api import main

    entered, release = Event(), Event()

    def worker(engine, mid):
        if mid == "first":
            entered.set()
            assert release.wait(8)
        return mid

    monkeypatch.setattr(main, "run_analysis", worker)
    with (
        TestClient(create_app(f"sqlite:///{db_dir / 'parallel.db'}")) as client,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        url = "/matches/first/analyses"
        request = pool.submit(client.post, url)
        try:
            assert entered.wait(5)
            assert client.post(url).status_code == 409
            assert client.post("/matches/second/analyses").status_code == 200
        finally:
            release.set()
        assert request.result().status_code == 200
        assert client.post(url).status_code == 200

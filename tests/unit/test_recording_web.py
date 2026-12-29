"""녹화 관제 웹 API 테스트. 데모 부품만 쓴다 (실제 게임·FFmpeg·Windows 없음)."""

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chronos.paths import ROOT
from chronos.recording.service import RecorderService
from chronos.recording.synthetic import write_synthetic_session
from chronos.recording.web.app import create_app

TOKEN = "test-token"
H = {"X-Chronos-Token": TOKEN}


@pytest.fixture
def svc(tmp_path):
    s = RecorderService(tmp_path, demo=True)
    yield s
    s.shutdown()


@pytest.fixture
def client(svc):
    return TestClient(create_app(svc, TOKEN))


def test_page_and_api_require_token(client):
    assert client.get("/").status_code == 403
    assert client.get("/?t=wrong").status_code == 403
    page = client.get(f"/?t={TOKEN}")
    assert (
        page.status_code == 200
        and TOKEN in page.text
        and "__CHRONOS_TOKEN__" not in page.text
    )
    assert client.get("/api/status").status_code == 403
    assert (
        client.post("/api/record/start", headers={"X-Chronos-Token": "x"}).status_code
        == 403
    )


def test_manual_record_start_stop_and_live_feed(client, svc):
    r = client.post("/api/record/start", headers=H)
    assert r.status_code == 200
    sid = r.json()["session_id"]
    assert (
        client.post("/api/record/start", headers=H).status_code == 409
    )  # 이미 녹화 중

    core = svc.rec.core
    for _ in range(30):
        core.input_poller.poll_once()
    st = client.get("/api/status", headers=H).json()
    assert st["recording"] and st["session_id"] == sid and st["live"]["inputs"] > 0
    live = client.get("/api/live", headers=H).json()
    assert live["recording"] and live["inputs"] and live["region"] == [0, 0, 1920, 1080]

    # 녹화 중에는 설정 변경 불가 (자동 켜기·끄기만 허용)
    assert client.put("/api/settings", headers=H, json={"fps": 30}).status_code == 409
    assert (
        client.put("/api/settings", headers=H, json={"auto": False}).status_code == 200
    )

    stop = client.post("/api/record/stop", headers=H).json()
    assert stop == {"session_id": sid, "status": "completed"}
    assert client.post("/api/record/stop", headers=H).status_code == 409

    # 끝난 뒤 상태: 실시간 값은 없고, 마지막 녹화의 최종 숫자를 따로 준다
    st2 = client.get("/api/status", headers=H).json()
    assert st2["live"] is None and st2["last"]["session_id"] == sid
    assert (
        st2["last"]["inputs"] >= st["live"]["inputs"]
        and st2["last"]["status"] == "completed"
    )

    # 끝난 뒤에도 마지막 녹화의 입력 활동·궤적을 멈춘 채로 돌려준다 (새 기록 없음)
    ended = client.get("/api/live", headers=H).json()
    assert ended["recording"] is False and ended["ended"] is True
    # 녹화 중 화면에 보이던 기록이 그대로 남아 있다 (녹화 스레드가 그 사이 더 읽었을 수 있어 포함 관계로 본다)
    assert (
        ended["session_id"] == sid and len(ended["inputs"]) >= len(live["inputs"]) > 0
    )
    assert ended["now_ms"] == max(
        r["t_ms"] for r in ended["inputs"]
    )  # 시계는 마지막 기록에 멈춤
    for _ in range(10):  # 끝난 뒤 입력을 더 읽어도 화면용 기록은 늘지 않는다
        assert svc.rec.core is None
    assert client.get("/api/live", headers=H).json()["inputs"] == ended["inputs"]


def test_live_feed_empty_before_any_recording(client):
    assert client.get("/api/status", headers=H).json()["last"] is None
    live = client.get("/api/live", headers=H).json()
    assert (
        live["recording"] is False and live["inputs"] == [] and live["now_ms"] is None
    )


def test_settings_validation(client):
    assert (
        client.put("/api/settings", headers=H, json={"encoder": "bad"}).status_code
        == 400
    )
    assert client.put("/api/settings", headers=H, json={"nope": 1}).status_code == 400
    ok = client.put(
        "/api/settings", headers=H, json={"fps": 30, "width": 2560, "height": 1440}
    )
    assert ok.status_code == 200 and ok.json()["fps"] == 30


def test_sessions_detail_insights_and_delete(client, svc, tmp_path):
    sid = "rec_20000101T000000_test"
    write_synthetic_session(tmp_path, sid)
    rows = client.get("/api/sessions", headers=H).json()
    assert [r["session_id"] for r in rows] == [sid] and rows[0]["problems"] == 0

    d = client.get(f"/api/sessions/{sid}", headers=H).json()
    assert (
        d["counts"]["inputs"] > 0 and d["problems"] == [] and d["match_id"] == "SYNTH_1"
    )
    ins = client.get(f"/api/sessions/{sid}/insights", headers=H).json()
    assert ins["activity"] and ins["events"][0]["name"] == "ChampionKill"
    assert ins["game_start_t_ms"] == 5000  # 합성 세션: 게임 0초 = t_ms 5000

    assert client.delete(f"/api/sessions/{sid}", headers=H).status_code == 200
    assert not (tmp_path / "recordings" / sid).exists()
    assert client.get(f"/api/sessions/{sid}", headers=H).status_code == 404


@pytest.mark.parametrize("sid", ["..", "rec_..", "x", "rec_a%2F..%2F..", "rec_none"])
def test_bad_session_ids_are_rejected(client, sid):
    assert client.get(f"/api/sessions/{sid}", headers=H).status_code == 404
    assert client.delete(f"/api/sessions/{sid}", headers=H).status_code in (404, 405)


def test_cannot_delete_recording_session(client, svc):
    sid = client.post("/api/record/start", headers=H).json()["session_id"]
    assert client.delete(f"/api/sessions/{sid}", headers=H).status_code == 409


def test_auto_recording_through_service_with_fake_game(tmp_path):
    game = {"on": False}

    def fetch():
        if not game["on"]:
            return None
        return {
            "activePlayer": {"riotId": "Tester#KR1"},
            "allPlayers": [
                {"riotId": "Tester#KR1", "championName": "Alpha", "team": "ORDER"}
            ],
            "gameData": {"gameTime": 5.0},
        }

    svc = RecorderService(tmp_path, demo=True, fetch=fetch)
    svc.tick()
    game["on"] = True
    svc.tick()
    svc.tick()
    assert svc.status()["recording"]
    game["on"] = False
    for _ in range(5):
        svc.tick()
    assert not svc.status()["recording"]
    assert svc.sessions()[0]["status"] == "completed"
    assert any("녹화 시작 (자동)" in e["msg"] for e in svc.logs())


def test_preflight_runs(svc):
    svc.run_preflight(wait=True)
    res = svc.preflight_result()
    names = [c["name"] for c in res["checks"]]
    assert "모드" in names and "FFmpeg" in names and "저장 공간" in names


def test_web_script_refuses_real_mode_on_non_windows(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "record_web", Path(ROOT) / "scripts" / "record_web.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.sys, "platform", "linux")
    assert mod.main(["--no-browser"]) == 2


def test_orphan_recording_sessions_are_marked_incomplete(tmp_path):
    import json

    sid = "rec_20000101T000000_orph"
    d = write_synthetic_session(tmp_path, sid)
    data = json.loads((d / "session.json").read_text(encoding="utf-8"))
    data["status"] = "recording"  # 전원이 꺼져 마무리 못 한 상태
    (d / "session.json").write_text(json.dumps(data), encoding="utf-8")

    svc = RecorderService(tmp_path, demo=True)
    row = svc.sessions()[0]
    assert row["status"] == "incomplete"
    assert any("비정상 종료" in w for w in svc.detail(sid)["warnings"])


def test_page_hidden_attribute_beats_button_style():
    """실제 모드에서 데모 버튼이 보이던 문제: .btn 의 display 가 hidden 속성을 덮어썼다."""
    from chronos.recording.web.app import STATIC

    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "[hidden]{display:none !important}" in html


def test_page_stays_light_while_recording():
    """관제 화면이 GPU 를 써서 녹화 프레임을 빼앗지 않게: 무한 애니메이션 금지, 녹화 중 느린 갱신."""
    from chronos.recording.web.app import STATIC

    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "infinite" not in html
    assert "S.recording ? REC_POLL_MS" in html  # 상태
    assert "setTimeout(pollLive, REC_POLL_MS)" in html  # 그래프·궤적


# ---------------------------------------------------------------- 리플레이 모드
class _Game:
    def __init__(self, gid):
        self.game_id, self.created_ms, self.game_mode = gid, 0, "CLASSIC"
        self.map_id, self.duration_s = 11, 900
        self.champion_name, self.win, self.kda = "아리", True, (3, 1, 5)


class _Person:
    def __init__(self, pid, alias, team, me=False):
        self.participant_id, self.champion_alias, self.champion_name = pid, alias, alias
        self.team, self.is_me, self.champion_id = team, me, pid


class _FakeLcu:
    def recent_games(self, n):
        return [_Game(42)]

    def replay_state(self, gid):
        return "watch"

    def participants(self, gid):
        return [_Person(1, "Ahri", "blue"), _Person(7, "LeeSin", "red", me=True)]


class _FakeReplay:
    """가짜 리플레이 녹화기: 실제 게임 없이 세션 하나를 만든다."""

    def __init__(self, store, log, gate):
        self.store, self.log, self.gate, self.calls = store, log, gate, []

    def run(self, game_id, follow, *, start_s=0.0, end_s=None):
        from types import SimpleNamespace

        self.calls.append((game_id, follow, start_s, end_s))
        self.log("녹화 시작")
        self.gate.wait(5)
        d = write_synthetic_session(self.store)
        return SimpleNamespace(session_dir=d, status="completed", warnings=["w"])


def test_replay_mode_through_web(tmp_path):
    import threading
    import time

    gate = threading.Event()
    made = []

    def factory(lcu, log):
        made.append(_FakeReplay(tmp_path, log, gate))
        return made[-1]

    svc = RecorderService(
        tmp_path, demo=True, lcu_factory=_FakeLcu, replay_factory=factory
    )
    c = TestClient(create_app(svc, TOKEN))
    games = c.get("/api/replay/games", headers=H).json()
    assert games[0]["game_id"] == 42 and games[0]["replay_state"] == "watch"
    people = c.get("/api/replay/games/42/people", headers=H).json()
    assert {"participant_id", "champion_alias", "team", "is_me"} <= set(people[1])
    assert not any(
        "name" in k and "champion" not in k for k in people[1]
    )  # 소환사 이름 없음

    r = c.post(
        "/api/replay/start",
        headers=H,
        json={"game_id": 42, "follow": "me", "start_s": 300, "minutes": 3},
    )
    assert r.status_code == 200 and r.json()["running"]
    # 리플레이 녹화 중에는 두 번째 시작·화면 녹화가 막힌다
    assert (
        c.post("/api/replay/start", headers=H, json={"game_id": 42}).status_code == 409
    )
    assert svc._auto_blocked()
    gate.set()
    for _ in range(50):
        if not svc.replay_running():
            break
        time.sleep(0.05)
    job = c.get("/api/replay/status", headers=H).json()["job"]
    assert job["state"] == "done" and job["session_id"].startswith("rec_")
    assert made[0].calls == [(42, "me", 300.0, 480.0)]
    assert (
        c.post(
            "/api/replay/start", headers=H, json={"game_id": 42, "minutes": 999}
        ).status_code
        == 422
    )
    svc.shutdown()


def test_replay_mode_unavailable_in_plain_demo(client):
    assert client.get("/api/replay/games", headers=H).status_code == 409


def test_auto_recording_skips_replay_screen(tmp_path):
    def fetch():
        return {
            "activePlayer": {"riotId": "Tester#KR1"},
            "allPlayers": [
                {"riotId": "Tester#KR1", "championName": "A", "team": "ORDER"}
            ],
            "gameData": {"gameTime": 5.0},
        }

    svc = RecorderService(tmp_path, demo=True, fetch=fetch, replay_screen=lambda: True)
    for _ in range(4):
        svc.tick()
    assert not svc.status()["recording"]
    assert sum("리플레이 화면" in e["msg"] for e in svc.logs()) == 1
    svc.shutdown()


def test_exit_button_saves_recording_then_stops_server(tmp_path):
    import time

    called = []
    svc = RecorderService(tmp_path, demo=True)
    c = TestClient(create_app(svc, TOKEN, on_exit=lambda: called.append(True)))
    c.post("/api/record/start", headers=H)
    r = c.post("/api/app/shutdown", headers=H).json()
    assert r["stopping"] and r["saved_session"].startswith("rec_")
    assert not svc.status()["recording"]  # 녹화는 끝내고 저장
    assert svc.sessions()[0]["status"] == "completed"
    for _ in range(40):
        if called:
            break
        time.sleep(0.05)
    assert called == [True]  # 응답 뒤 서버 끄기
    assert c.post("/api/app/shutdown").status_code == 403  # 토큰 필요
    svc.shutdown()


def test_exit_refused_during_replay_and_without_hook(tmp_path):
    import threading

    gate = threading.Event()
    svc = RecorderService(
        tmp_path, demo=True, lcu_factory=_FakeLcu,
        replay_factory=lambda lcu, log: _FakeReplay(tmp_path, log, gate),
    )  # fmt: skip
    c = TestClient(create_app(svc, TOKEN, on_exit=lambda: None))
    c.post("/api/replay/start", headers=H, json={"game_id": 42})
    assert c.post("/api/app/shutdown", headers=H).status_code == 409
    gate.set()
    assert (
        TestClient(create_app(svc, TOKEN))
        .post("/api/app/shutdown", headers=H)
        .status_code
        == 409
    )
    svc.shutdown()


def test_background_mode_writes_log_and_reopens_running_panel(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "record_web", ROOT / "scripts/record_web.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    opened = []
    monkeypatch.setattr(mod.webbrowser, "open", lambda u: opened.append(u))
    monkeypatch.setattr(mod, "_port_busy", lambda h, p: True)
    url_file = mod._url_file(8765)
    url_file.parent.mkdir(parents=True)
    url_file.write_text("http://127.0.0.1:8765/?t=abc\n", encoding="utf-8")
    assert mod.main(["--demo"]) == 0  # 이미 켜져 있으면 새로 켜지 않고 화면만 다시 연다
    assert opened == ["http://127.0.0.1:8765/?t=abc"]

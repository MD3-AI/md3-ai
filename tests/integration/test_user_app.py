import re

from fastapi.testclient import TestClient

from chronos.api.main import create_app


def test_user_app_is_separate_and_login_is_screen_only(tmp_path):
    with TestClient(create_app(f"sqlite:///{tmp_path / 'app.db'}")) as client:
        page = client.get("/app")
        old = client.get("/")
    assert page.status_code == old.status_code == 200
    assert 'id="studio"' in old.text and 'id="studio"' not in page.text
    for screen in ("landing", "login", "home", "games", "analysis"):
        assert f'<section class="screen" id="{screen}"' in page.text

    # 로그인 기능이 생기기 전에는 입력값을 보내거나 저장할 통로가 없어야 한다.
    form = re.search(
        r'<form[^>]*id="loginForm".*?</form>', page.text, re.DOTALL
    ).group()
    assert not re.search(r"\s(name|action|method)=", form)
    assert not re.search(r"localStorage|sessionStorage|document\.cookie", page.text)
    # 글꼴이나 스크립트를 외부에서 불러오지 않는다.
    assert not re.search(r'(src|href)="(https?:)?//', page.text)


def test_home_video_stays_on_this_pc(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path))
    app = create_app(f"sqlite:///{tmp_path / 'app.db'}")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.get("/app/font.woff2").content[:4] == b"wOF2"
        assert client.get("/app/home-video").status_code == 404
        (tmp_path / "ui").mkdir()
        (tmp_path / "ui" / "home.mp4").write_bytes(b"video")
        assert client.get("/app/home-video").content == b"video"
        outside = {"X-Forwarded-For": "203.0.113.5"}
        assert client.get("/app/home-video", headers=outside).status_code == 403

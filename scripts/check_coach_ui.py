"""개발용 Chrome 복기 화면 검사. 합성 장면과 모의 응답만 사용한다."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


def main():
    html = (Path(__file__).resolve().parents[1] / "frontend/index.html").read_text(
        encoding="utf8"
    )
    calls = []
    errors = []

    def routes(route):
        req = route.request
        if req.resource_type == "document":
            route.fulfill(body=html, content_type="text/html")
        elif req.url.endswith("/history/config"):
            route.fulfill(json={"desktop": True, "video_only": True})
        elif req.url.endswith("/highlights"):
            route.fulfill(json=[])
        elif req.url.endswith("/coach/clip"):
            calls.append(req.post_data_json)
            mode = "template" if len(calls) == 1 else "local_order"
            route.fulfill(
                json={
                    "mode": mode,
                    "drill": "복기 과제",
                    "trace": {
                        "model": "qwen3:8b",
                        "attempts": 1,
                        "warnings": [],
                        "prompt_version": "test",
                        "elapsed_ms": 10,
                    },
                }
            )
        else:
            route.abort()

    with TemporaryDirectory() as d, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", routes)
        page.goto("http://localhost/")
        expect(page.locator("#historyTab")).to_be_hidden()
        assert page.evaluate("detect([[0,100],[2,null],[4,10]]).length") == 0
        assert page.evaluate("detect([[0,70],[2,40]]).length") == 0
        assert page.evaluate("detect([[0,95],[2,60]]).length") == 1
        page.evaluate("report([[0,95],[2,25],[4,25],[6,25],[8,25],[10,25],[12,25]])")
        cards = page.locator("#findings article")
        expect(cards).to_have_count(3)
        summary = cards.first
        event = cards.nth(1)
        answers = event.locator(".choice button")
        answers.first.click()
        expect(summary).to_contain_text("미완료 2")
        answers.nth(4).click()
        expect(summary).to_contain_text("복기 완료 1")
        event.locator(".choice .jump").click()
        expect(event).to_contain_text("기본 과제")
        event.get_by_text("AI 다시 시도").click()
        expect(event).to_contain_text("Qwen3 · 복기 과제")
        expect(event.locator("details")).to_have_count(1)
        assert (
            calls
            == [{"kind": "drop", "start": 0, "answer": "engage", "context": "risk"}] * 2
        )
        cards.last.locator(".choice button").nth(2).click()
        expect(summary).to_contain_text("판단 보류 1")
        summary.locator("input").fill("아군 합류 확인")
        with page.expect_download() as download:
            summary.locator("button").click()
        path = Path(d) / "report.txt"
        download.value.save_as(path)
        text = path.read_text(encoding="utf8")
        assert all(
            term in text
            for term in (
                "아군 합류 확인",
                "Qwen3 · 복기 과제",
                "판단 보류",
                "대안 ·",
                "10ms",
            )
        )
        answers.nth(5).click()
        expect(event).not_to_contain_text("Qwen3")
        expect(summary).to_contain_text("판단 보류 2")
        for width in (320, 390, 1280):
            page.set_viewport_size({"width": width, "height": 790})
            assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert not errors, errors
        browser.close()
    print("Chronos coaching UI OK")


if __name__ == "__main__":
    main()

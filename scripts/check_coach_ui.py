"""개발용 Chrome 복기 화면 검사. 합성 장면과 모의 응답만 사용한다."""

from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


def check_explanations(page):
    """AI 설명은 모델이 쓴 장면에만 보이고, 태그는 글자로만 나온다."""
    choice = {
        "action": "disengage", "title": "빠지기", "conditions": ["조건"],
        "benefit": "효과", "tradeoffs": ["부담"], "evidence_ids": ["ev"],
        "confidence": "low",
    }  # fmt: skip
    card = {
        "location": "미드",
        "mode": "compare",
        "message": "상황",
        "choices": [choice],
    }
    data = {
        "coaching": [
            {**card, "scene_id": "a", "decision_ms": 1000},
            {**card, "scene_id": "b", "decision_ms": 2000},
        ],
        "explanations": [
            {
                "scene_id": scene,
                "source": source,
                "choices": [{"action": "disengage", "explanation": text}],
            }
            for scene, source, text in (
                ("a", "llm", "<b>물러나면</b> 안전해요."),
                ("b", "template", "고정 문장"),
            )
        ],
    }
    page.evaluate(
        """async data => {
            api = async () => data; openVideo = () => {};
            await review({id: 'test', champion: '시험'}, null)
        }""",
        data,
    )
    cards = page.locator("#panel article")
    expect(cards).to_have_count(2)
    expect(cards.first).to_contain_text("쉬운 설명 · <b>물러나면</b> 안전해요.")
    expect(cards.first).to_contain_text("판단과 근거는 규칙이")
    expect(cards.last).not_to_contain_text("쉬운 설명")


def check_analysis(page):
    """장면 분석은 근거와 함께 보이고, 보류하면 대안이 없다. 태그는 글자로만 나온다."""
    option = {
        "action": "행동", "condition": "조건문", "cost": "부담문", "facts": ["count"],
    }  # fmt: skip
    data = {
        "facts": {"count": "우리 팀 2명"},
        "outcome": ["나중 화면"],
        "hold_reason": None,
        "rough_detector": False,
        "detector": "test",
        "trace": {"warning": None, "elapsed_ms": 1},
        "analysis": {
            "reading": "<b>해석</b>",
            "reading_facts": ["count"],
            "options": [option, option],
            "check": "질문",
        },
    }
    show = "d => { $('findings').replaceChildren(analysisView(d)) }"
    box = page.locator("#findings")
    page.evaluate(show, data)
    for text in (
        "<b>해석</b>",
        "근거 · 우리 팀 2명",
        "대안 2 · 행동",
        "판단에는 쓰지 않음",
    ):
        expect(box).to_contain_text(text)
    page.evaluate(show, {**data, "analysis": None, "hold_reason": "시야 미확인"})
    expect(box).to_contain_text("판단 보류 · 시야 미확인")
    expect(box).not_to_contain_text("대안 1")


def check_fights(page):
    """팀을 바꾸면 같은 교전의 판정이 바뀌고, 처음에는 중요한 교전만 보인다."""

    def side(grade, title):
        tip = {
            "kind": "skill",
            "who": "럭스",
            "when": "<b>Q</b> 빗나감",
            "do": "아껴 쓰기",
        }
        return {"grade": grade, "title": title, "why": [], "advice": [tip]}

    fight = {
        "start_ms": 61000, "end_ms": 70000, "place": "미드",
        "blue": side("bad", "피했어야 할 교전"), "red": side("good", "좋은 교전"),
    }  # fmt: skip
    data = {
        "teams": {"blue": ["워윅", "럭스"], "red": ["요네", "럭스"]},
        "fights": [{**fight, "weight": i} for i in range(9)]
        + [{**fight, "weight": 99, "blue": {**fight["blue"], "advice": []}}],
    }
    lane = {"grade": "good", "title": "탑 · 오른 대 요네", "why": [], "advice": []}
    phase = {"lanes": [lane], "jungle": None, "objectives": []}
    data["phases"] = {"blue": phase, "red": phase}
    data["compared"] = {"matches": 400, "patches": {"16.24": 400}}
    page.evaluate("d => { $('match').hidden = false; showFights(d) }", data)
    cards = page.locator("#fights .fight")
    expect(cards).to_have_count(8)  # 조언이 없는 교전은 보이지 않는다
    cards = cards.first
    for text in (
        "나쁨 · 피했어야 할 교전",
        "럭스 · 스킬 사용",
        "<b>Q</b> 빗나감",
    ):
        expect(cards).to_contain_text(text)
    page.locator("#fights").get_by_role("button", name="워윅", exact=True).click()
    expect(page.locator("#fights .fight")).to_have_count(0)  # 럭스 조언만 있다
    page.locator("#fights").get_by_text("레드 팀").click()
    expect(cards).to_contain_text("좋음 · 좋은 교전")
    expect(page.locator("#fights")).to_contain_text("상위 티어 400경기(패치 16.24)")
    page.locator("#fights").get_by_text("배울 점이 있는 교전 10개 모두 보기").click()
    expect(page.locator("#fights .fight")).to_have_count(10)
    page.locator("#fights").get_by_text("라인전", exact=True).click()
    expect(cards).to_contain_text("좋음 · 탑 · 오른 대 요네")
    page.locator("#fights").get_by_text("정글 동선", exact=True).click()
    expect(page.locator("#fights")).to_contain_text("해당하는 기록이 없습니다")


def check_scenes(page):
    """직접 고른 영상을 시계 하나로 연결하면 맞는 피드백에만 장면 보기가 생긴다."""
    clip = page.evaluate(
        """async () => {
          const c = document.createElement('canvas'); c.width = 64; c.height = 36;
          const x = c.getContext('2d'), out = [], r = new MediaRecorder(c.captureStream(20));
          r.ondataavailable = e => out.push(e.data); r.start();
          for (let i = 0; i < 30; i++) {
            x.fillStyle = i % 2 ? 'red' : 'blue'; x.fillRect(0, 0, 64, 36);
            await new Promise(d => setTimeout(d, 100));
          }
          const end = new Promise(d => r.onstop = d); r.stop(); await end;
          return Array.from(new Uint8Array(await new Blob(out).arrayBuffer()));
        }"""
    )

    def tip(kind, name, clips):
        return {"kind": kind, "who": "럭스", "when": name, "do": "", "clips": clips}

    tips = [
        tip("skill", "안", [[61_000, 63_000]]),
        tip("map", "밖", [[90_000, 99_000]]),
        tip("check", "확인거리", [[61_000, 62_000]]),
        tip("check", "못 봄", [[90_000, 99_000]]),
    ]
    side = {"grade": "bad", "title": "교전", "why": [], "advice": tips}
    phase = {"lanes": [], "jungle": None, "objectives": []}
    data = {
        "teams": {"blue": ["럭스"], "red": ["요네"]},
        "phases": {"blue": phase, "red": phase},
        "fights": [
            {"start_ms": 62_000, "end_ms": 62_000, "place": "미드", "weight": 1,
             "blue": side, "red": side}
        ],
    }  # fmt: skip
    page.evaluate("d => { shown = d; $('link').hidden = false; showFights(d) }", data)
    boxes = page.locator("#fights .do")
    expect(boxes).to_have_count(2)  # 볼 영상이 없으면 확인하라고 하지 않는다
    page.locator("#linkFile").set_input_files(
        {"name": "my.webm", "mimeType": "video/webm", "buffer": bytes(clip)}
    )
    # 브라우저가 만든 WebM 은 길이 정보가 없어 끝까지 한 번 옮겨 알아낸다
    page.evaluate(
        """async () => {
          const v = $('linkVideo');
          if (v.readyState < 1) await new Promise(d => v.onloadedmetadata = d);
          if (!Number.isFinite(v.duration)) {
            v.currentTime = 1e6; await new Promise(d => v.ondurationchange = d);
          }
          v.currentTime = 0; await new Promise(d => v.onseeked = d);
        }"""
    )
    page.locator("#linkClock").fill("1:99")
    page.locator("#linkSet").click()
    expect(page.locator("#linkStatus")).to_contain_text("11:18처럼")
    page.locator("#linkClock").fill("1:01")
    page.locator("#linkSet").click()
    expect(boxes).to_have_count(3)
    expect(page.locator("#fights")).to_contain_text("확인거리")
    page.get_by_role("button", name="영상 있는 피드백만").click()
    expect(boxes).to_have_count(2)
    button = boxes.first.get_by_role("button", name="1:01 장면 보기")
    button.click()
    expect(boxes.first.locator("video")).to_have_count(1)
    boxes.nth(1).get_by_role("button").click()  # 한 번에 한 장면만 재생한다
    expect(page.locator("#fights video")).to_have_count(1)
    boxes.nth(1).get_by_role("button").click()
    expect(page.locator("#fights video")).to_have_count(0)


def check_recent(page):
    """닉네임으로 찾은 경기를 고르면 내 팀과 챔피언이 선택된다."""
    tips = [
        {"kind": "skill", "who": n, "when": "때", "do": n + " 할 일"}
        for n in ("요네", "리 신")
    ]
    side = {"grade": "bad", "title": "교전", "why": [], "advice": tips}
    phase = {"lanes": [], "jungle": None, "objectives": []}
    data = {
        "teams": {"blue": ["워윅"], "red": ["요네", "리 신"]},
        "champions": {"yone": "요네"},
        "phases": {"blue": phase, "red": phase},
        "fights": [
            {
                "start_ms": 0,
                "end_ms": 0,
                "place": "미드",
                "weight": 1,
                "blue": side,
                "red": side,
            }
        ],
    }
    row = {
        "id": "KR_1",
        "champion": "Yone",
        "win": True,
        "kda": [1, 2, 3],
        "queue": "솔로 랭크",
    }
    page.evaluate(
        "([rows, data]) => { api = async path => path === '/history' ? { matches: rows } : data }",
        [[row], data],
    )
    page.fill("#matchId", "연습#KR1")
    page.press("#matchId", "Enter")
    page.locator("#fights .row").click()
    expect(page.locator("#fights")).to_contain_text("요네 할 일")
    expect(page.locator("#fights")).not_to_contain_text("리 신 할 일")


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
        answers = event.locator(".choice:not(.analysis) button")
        answers.first.click()
        expect(summary).to_contain_text("미완료 2")
        answers.nth(4).click()
        expect(summary).to_contain_text("복기 완료 1")
        event.locator(".choice:not(.analysis) .jump").click()
        expect(event).to_contain_text("기본 과제")
        event.get_by_text("AI 다시 시도").click()
        expect(event).to_contain_text("Qwen3 · 복기 과제")
        expect(event.locator(".choice:not(.analysis) details")).to_have_count(1)
        assert (
            calls
            == [{"kind": "drop", "start": 0, "answer": "engage", "context": "risk"}] * 2
        )
        cards.last.locator(".choice:not(.analysis) button").nth(2).click()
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
        check_explanations(page)
        check_analysis(page)
        check_fights(page)
        check_scenes(page)
        check_recent(page)
        assert not errors, errors
        browser.close()
    print("Chronos coaching UI OK")


if __name__ == "__main__":
    main()

"""분석 실행에 설명 단계가 연결됐는지: 모델이 있든 없든 판단은 같아야 한다."""

import pytest
from sqlalchemy import select

from chronos.agents.llm import LLMError
from chronos.collectors.fixture import load_fixture
from chronos.pipeline.offline import run_analysis
from chronos.storage.database import open_db, runs, save_match


class DeadLLM:
    model = "dead"
    calls = 0

    def generate(self, messages, schema):
        self.calls += 1
        raise LLMError("ConnectError")


@pytest.mark.parametrize("llm", [None, DeadLLM()])
def test_run_completes_with_template_text(tmp_path, llm):
    engine = open_db(f"sqlite:///{tmp_path / 'm.db'}", initialize=True)
    try:
        mid = save_match(engine, load_fixture())
        rid = run_analysis(engine, mid, persist_log=False, llm=llm)
        with engine.connect() as db:
            state = db.scalar(select(runs.c.data).where(runs.c.run_id == rid))
    finally:
        engine.dispose()
    assert state["status"] == "partial" and state["stage"] == "done"
    notes, cards = state["explanations"], state["coaching"]
    assert [n["scene_id"] for n in notes] == [c["scene_id"] for c in cards]
    assert [n["summary"] for n in notes] == [c["message"] for c in cards]
    assert {n["source"] for n in notes} == {"template"}
    if llm:
        assert llm.calls == 1  # 보류한 두 장면은 모델에 묻지 않는다
        assert notes[0]["warning"] == "llm_failed:ConnectError"

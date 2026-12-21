"""로컬 합성 경기만 읽는다."""

from pathlib import Path
from typing import Literal

from pydantic import model_validator

from chronos.schemas.contracts import (
    Contract,
    EventRecord,
    MatchRecord,
    Scene,
    VideoArtifact,
)

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests/fixtures"


class Fixture(Contract):
    schema_version: Literal["1.0"]
    match: MatchRecord
    video_artifact: VideoArtifact
    events: list[EventRecord]
    scenes: list[Scene]

    @model_validator(mode="after")
    def check_links(self):
        if self.match.source != "fixture":
            raise ValueError("합성 경기만 지원합니다")
        for item in [*self.events, *self.scenes, self.video_artifact]:
            if item.match_id != self.match.match_id:
                raise ValueError("match_id 불일치")
        players = {p.participant_id for p in self.match.participants}
        for ids in [
            *(e.participant_ids for e in self.events),
            *(s.subject_participant_ids for s in self.scenes),
        ]:
            if not players.issuperset(ids):
                raise ValueError("등록되지 않은 참가자")
        for keys in (
            [s.scene_id for s in self.scenes],
            [e.event_id for e in self.events],
        ):
            if len(keys) != len(set(keys)):
                raise ValueError("중복 ID")
        return self


def load_fixture():
    return Fixture.model_validate_json(
        (FIXTURES / "fixture_001_match.json").read_bytes()
    )

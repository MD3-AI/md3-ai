"""SQLite 저장소. 원본 ID는 JSON 안에 유지하고 내부 키로 UUID를 쓴다."""

import json
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import (
    DDL,
    JSON,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    select,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import make_url

from chronos.api.settings import settings
from chronos.collectors.fixture import Fixture
from chronos.paths import project_path

NS = uuid5(NAMESPACE_URL, "https://github.com/MD3-AI/md3-ai/chronos/v1")


def data_id(*parts):
    return str(uuid5(NS, json.dumps(parts, ensure_ascii=False, separators=(",", ":"))))


metadata = MetaData()


def payload_table(name, *keys):
    return Table(name, metadata, *keys, Column("data", JSON, nullable=False))


def key(name, target=None):
    refs = [ForeignKey(target)] if target else []
    return Column(name, String, *refs, primary_key=True)


matches = payload_table("matches", key("match_id"))


def child(name, pk):
    return payload_table(
        name,
        key(pk),
        Column("match_id", ForeignKey("matches.match_id"), nullable=False, index=True),
    )


participants = child("participants", "participant_id")
events = child("events", "event_id")
artifacts = child("artifacts", "artifact_id")
scenes = child("scenes", "scene_id")
runs = child("analysis_runs", "run_id")
features = payload_table(
    "features",
    key("run_id", "analysis_runs.run_id"),
    key("scene_id", "scenes.scene_id"),
)
evidence = payload_table(
    "evidence",
    key("run_id", "analysis_runs.run_id"),
    key("scene_id", "scenes.scene_id"),
    key("evidence_id"),
)
reports = payload_table("reports", key("run_id", "analysis_runs.run_id"))
# 사람이 채점한 조언. Riot 경기 원본은 저장하지 않으므로 matches 를 참조하지 않는다
advice_grades = payload_table("advice_grades", key("match_id"), key("advice_id"))
# 가르친 내용을 읽고 로컬 모델이 쓴 조언. 챔피언마다 다시 만들면 통째로 바꾼다
ai_advice = payload_table("ai_advice", key("match_id"), key("champion"))
# 어느 경기에나 쓰는 사람의 판단 기준
coach_principles = payload_table("coach_principles", key("principle_id"))
# 장면 리포트 검수. scene_id 는 리포트 안의 원본 장면 키다
feedback_revisions = payload_table(
    "feedback_revisions",
    key("feedback_id"),
    Column("revision", Integer, primary_key=True),
    Column("run_id", ForeignKey("reports.run_id"), nullable=False),
    Column("scene_id", String, nullable=False),
)
for action in ("UPDATE", "DELETE"):
    event.listen(
        feedback_revisions,
        "after_create",
        DDL(
            f"CREATE TRIGGER feedback_no_{action.lower()} BEFORE {action} "
            "ON feedback_revisions BEGIN "
            "SELECT RAISE(ABORT, 'feedback_revisions is append-only'); END"
        ),
    )
# 장면마다 최신 번호(version)와 마지막으로 확정한 번호(active_revision)
feedback_selection = Table(
    "feedback_selection",
    metadata,
    key("run_id", "reports.run_id"),
    key("scene_id"),
    Column("feedback_id", String, nullable=False, unique=True),
    Column("version", Integer, nullable=False),
    Column("active_revision", Integer),
    ForeignKeyConstraint(
        ["feedback_id", "version"],
        ["feedback_revisions.feedback_id", "feedback_revisions.revision"],
        deferrable=True,
        initially="DEFERRED",
    ),
)


def database_url():
    return settings().database_url


def sqlite_url(url):
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        raise ValueError("SQLite만 지원합니다")
    if (
        parsed.database
        and parsed.database != ":memory:"
        and not parsed.query.get("uri")
    ):
        db_path = project_path(parsed.database)
        parsed = parsed.set(database=str(db_path))
    return parsed


def open_db(url, *, initialize=True):
    parsed = sqlite_url(url)
    if (
        parsed.database
        and parsed.database != ":memory:"
        and not parsed.query.get("uri")
    ):
        if initialize:
            project_path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        elif not project_path(parsed.database).is_file():
            raise FileNotFoundError("DB 미생성. demo 또는 init 실행 시 생성됩니다.")
    engine = create_engine(parsed)

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    if initialize:
        metadata.create_all(engine)
    return engine


def scene_key(mid, scene):
    # 수동 지정 장면은 대표 이벤트 ID 대신 원본 장면 키를 쓴다.
    return data_id(
        "scene",
        mid,
        scene.scene_type.value,
        scene.decision_ms,
        sorted(map(str, scene.subject_participant_ids)),
        scene.scene_id,
    )


def save_match(engine, bundle: Fixture):
    m = bundle.match
    mid = data_id("match", m.source, m.match_id)
    with engine.begin() as db:
        result = db.execute(
            insert(matches)
            .values(match_id=mid, data=bundle.to_dict())
            .on_conflict_do_nothing()
        )
        if result.rowcount == 0:
            if (
                db.scalar(select(matches.c.data).where(matches.c.match_id == mid))
                != bundle.to_dict()
            ):
                raise ValueError("같은 경기 ID에 다른 원본이 있습니다")
            return mid
        for table, rows in [
            (
                participants,
                [
                    (data_id("participant", mid, p.participant_id), p)
                    for p in m.participants
                ],
            ),
            (events, [(data_id("event", mid, e.event_id), e) for e in bundle.events]),
            (
                artifacts,
                [
                    (
                        data_id("artifact", mid, bundle.video_artifact.artifact_id),
                        bundle.video_artifact,
                    )
                ],
            ),
            (scenes, [(scene_key(mid, s), s) for s in bundle.scenes]),
        ]:
            pk = next(iter(table.primary_key)).name
            if rows:
                db.execute(
                    table.insert(),
                    [
                        {pk: k, "match_id": mid, "data": obj.to_dict()}
                        for k, obj in rows
                    ],
                )
    return mid

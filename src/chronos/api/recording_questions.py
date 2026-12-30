"""경기 번호가 없는 로컬 녹화에서 직접 확인할 수 있는 장면만 제시한다."""

import json

from chronos.api.studio import session_dir
from chronos.storage.database import data_id


def recording_items(sid: str) -> list[dict]:
    folder = session_dir(sid)
    meta = folder / "session.json"
    events = folder / "game_events.jsonl"
    video = folder / "video.mp4"
    if any(p.resolve() != p or not p.is_file() for p in (meta, events, video)):
        return []
    session = json.loads(meta.read_text("utf8"))
    sync = session["sync"]
    if (
        session["status"] != "completed"
        or session["capture_mode"] != "pov_recording"
        or session["game"].get("match_id")
        or sync["status"] != "aligned"
        or sync["fit_residual_ms_p95"] > 1000
    ):
        return []
    # 녹화 메타데이터는 경기 시각 - 영상 시각을 저장한다.
    offset = -round(sync["game_time_offset_ms"])
    duration = session["video"]["duration_ms"]
    out = []
    previous = None
    recent = []
    with events.open(encoding="utf8") as stream:
        for line in stream:
            row = json.loads(line)
            if row.get("kind") != "self_state":
                continue
            at, hp = row["game_time_ms"], row["payload"]["current_health"]
            recent = [(t, h) for t, h in recent if at - 8000 <= t < at]
            recent.append((at, hp))
            before, previous = previous, (at, hp)
            if not before or not (before[1] > 0 >= hp and 0 < at - before[0] <= 3000):
                continue
            if at + offset < 5000 or at + offset >= duration:
                continue
            start, end = max(0, -offset, at - 15000), min(duration - offset, at + 5000)
            seconds = round((at - recent[0][0]) / 1000)
            context = f"약 {seconds}초 전 체력 {round(recent[0][1])} → 0"
            out.append(
                {
                    "id": data_id("recording-question", sid, at),
                    "side": "local",
                    "group": "녹화 확인",
                    "title": "체력 0 직전",
                    "kind": "check",
                    "who": "녹화 플레이어",
                    "at_ms": at,
                    "when": f"{at // 60000}:{at // 1000 % 60:02d} {context}",
                    "do": "직전 영상을 보고 교전을 계속할지 물러날지 판단해 주세요.",
                    "clips": [[start, end]],
                    "recorded": {
                        "name": "개인 화면 녹화",
                        "url": f"/studio/recordings/{sid}/video",
                        "offset_ms": offset,
                        "start_ms": start,
                        "end_ms": end,
                        "verified": True,
                    },
                }
            )
    return out

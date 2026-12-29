"""리플레이 녹화 방식 비교: ① 본인 시점만 ② 주요 교전만 ③ 본인 시점 + 본인이 없던 교전.

`replay_mode --plan self` 와 `--plan fights` 로 찍은 결과표 두 개와 경기 타임라인을 읽는다.
③은 ①에 ②의 '본인이 관여하지 않은 교전' 구간을, ④는 ①에서 킬이 하나라도 화면 밖이었던
교전 구간을 더한 것이라 따로 찍지 않는다.

재는 것:
- 킬이 화면에 담긴 비율: 킬 순간 카메라가 비추는 땅과 킬 위치의 거리로 판단 (좌표 추정)
- 라인전(1:30~14:00) 중 본인을 따라간 시간 비율
- 교전 참여자 대비 화면에 보인 체력바 수 (모델 추정, 킬 3초 전~킬 순간의 최대. 킬이 화면 밖이면 0)
- 녹화에 걸린 시간

사용: python scripts/compare_replay_plans.py --timeline tl.json --me 8 --self-plan A.json --fights-plan B.json [--model hp_bars.onnx]
타임라인 json 은 {"duration": 초, "frames": [...]} (로컬 전용, 커밋하지 않음)
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from statistics import mean, median

from chronos.paths import artifact_root
from chronos.recording.replay_plan import group_by_place, read_timeline
from chronos.recording.timeline import SessionTimeline

LANE_MS = (90_000, 840_000)
# 카메라 좌표는 화면 가운데 땅보다 남쪽에 있다. 차이는 offsets() 로 잰다
# 화면 반쪽이 비추는 땅의 크기 (맵 좌표 어림값)
VIEW_HALF = (1_500, 1_000)
NEAR_MS = 2_500  # 카메라 기록이 킬 시각과 이보다 멀면 안 찍힌 것으로 본다


def load_path(session: Path) -> list[dict]:
    lines = (session / "camera_path.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines]


def camera_at(path: list[dict], game_ms: int) -> dict | None:
    if not path:
        return None
    p = min(path, key=lambda p: abs(p["game_time_ms"] - game_ms))
    return p if abs(p["game_time_ms"] - game_ms) <= NEAR_MS else None


def offsets(paths: list[tuple[int, list[dict]]], kills) -> list[tuple[float, float]]:
    """따라가던 챔피언이 죽은 순간의 (킬 위치 - 카메라): 그때는 화면 가운데가 킬 위치다."""
    out = []
    for follow, path in paths:
        for k in kills:
            p = camera_at(path, k.time_ms - 1_000)
            if k.victim == follow and p and p["following"]:
                out.append((k.x - p["x"], k.y - p["z"]))
    return out


def on_screen(path: list[dict], kill, shift: tuple[float, float]) -> bool:
    p = camera_at(path, kill.time_ms)
    return p is not None and (
        abs(kill.x - p["x"] - shift[0]) <= VIEW_HALF[0]
        and abs(kill.y - p["z"] - shift[1]) <= VIEW_HALF[1]
    )


def minutes(session: Path) -> float:
    s = json.loads((session / "session.json").read_text(encoding="utf-8"))
    a, b = (datetime.fromisoformat(s[k]) for k in ("started_at_utc", "ended_at_utc"))
    return (b - a).total_seconds() / 60


def bars_seen(detector, session: Path, kills) -> dict[int, int]:
    """킬마다 3초 전~킬 순간 1초 간격으로 본 챔피언 체력바의 최대 개수."""
    from chronos.vision.frames import iter_frames_at

    line = SessionTimeline.load(session)
    want: dict[int, list[int]] = {}
    for i, k in enumerate(kills):
        for back in (3_000, 2_000, 1_000, 0):
            v = line.video_ms(k.time_ms - back)
            if v is not None:
                want.setdefault(v, []).append(i)
    best: dict[int, int] = {}
    for f in iter_frames_at(session / "video.webm", sorted(want)):
        if not f.ok:
            continue
        n = len(detector.detect(f.image))
        for i in want[f.requested_video_time_ms]:
            best[i] = max(best.get(i, 0), n)
    return best


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--timeline", type=Path, required=True)
    p.add_argument("--me", type=int, required=True)
    p.add_argument("--self-plan", type=Path, required=True)
    p.add_argument("--fights-plan", type=Path, required=True)
    p.add_argument("--model", type=Path)
    p.add_argument(
        "--view-scale", type=float, default=1.0, help="화면 범위 어림값의 배율"
    )
    a = p.parse_args()
    global VIEW_HALF
    VIEW_HALF = tuple(v * a.view_scale for v in VIEW_HALF)

    kills, objectives = read_timeline(json.loads(a.timeline.read_text())["frames"])
    fights = group_by_place(kills, objectives)
    root = artifact_root() / "recordings"

    def clips(path: Path) -> list[dict]:
        rows = json.loads(path.read_text(encoding="utf-8"))["clips"]
        return [
            r | {"dir": root / r["session_id"]}
            for r in rows
            if r["status"] == "completed"
        ]

    own, every = clips(a.self_plan), clips(a.fights_plan)
    methods = {
        "① 본인 시점만": own,
        "② 교전만": every,
        "③ 본인 + 없던 교전": own + [c for c in every if not c["on_own_screen"]],
    }
    paths = {c["session_id"]: load_path(c["dir"]) for c in own + every}
    shifts = offsets(
        [(c["follow"], paths[c["session_id"]]) for c in own + every], kills
    )
    shift = (median(s[0] for s in shifts), median(s[1] for s in shifts))
    print(f"카메라 보정 {shift[0]:.0f}, {shift[1]:.0f} (기준 {len(shifts)}개): {[(round(x), round(y)) for x, y in shifts]}")  # fmt: skip

    detector = None
    if a.model:
        from chronos.vision.onnx_health_bars import OnnxScreenBarDetector

        detector = OnnxScreenBarDetector(a.model)
    seen = {
        c["session_id"]: bars_seen(detector, c["dir"], kills) if detector else {}
        for c in own + every
    }
    shown = {
        c["session_id"]: {
            i
            for i, k in enumerate(kills)
            if on_screen(paths[c["session_id"]], k, shift)
        }
        for c in own + every
    }
    own_shown = set().union(*(shown[c["session_id"]] for c in own))
    off_labels = {
        f.fight_id
        for f in fights
        if any(
            i not in own_shown
            for i, k in enumerate(kills)
            if any(k is q for q in f.kills)
        )
    }
    methods["④ 본인 + 화면 밖 교전"] = own + [
        c for c in every if c["label"] in off_labels
    ]
    # 화면 밖 킬에서 보인 체력바는 그 교전과 상관없는 챔피언이므로 세지 않는다
    seen = {
        sid: {i: n for i, n in v.items() if i in shown[sid]} for sid, v in seen.items()
    }
    main_ids = {id(k) for f in fights if f.highlights for k in f.kills}
    lane_seconds = range(LANE_MS[0], LANE_MS[1], 1000)
    for name, cs in methods.items():
        ps = [paths[c["session_id"]] for c in cs]
        hit = [any(on_screen(q, k, shift) for q in ps) for k in kills]
        main_hit = [h for h, k in zip(hit, kills, strict=True) if id(k) in main_ids]
        away = [h for h, k in zip(hit, kills, strict=True)
                if id(k) in main_ids and a.me not in _fight_of(fights, k).people]  # fmt: skip
        lane = mean(
            any(
                (q := camera_at(paths[c["session_id"]], t)) and q["following"]
                for c in cs
                if c["follow"] == a.me
            )
            for t in lane_seconds
        )
        line = (f"{name}: 킬 {sum(hit)}/{len(hit)} · 주요 교전 킬 {sum(main_hit)}/{len(main_hit)} · "
                f"본인 없던 교전 킬 {sum(away)}/{len(away)} · 라인전 {lane:.0%} · "
                f"녹화 {sum(minutes(c['dir']) for c in cs):.1f}분 ({len(cs)}구간)")  # fmt: skip
        if detector:
            ratio = [
                min(1, max((seen[c["session_id"]].get(i, 0) for c in cs), default=0) / len(k.people))
                for i, k in enumerate(kills) if id(k) in main_ids
            ]  # fmt: skip
            line += f" · 참여자 체력바 {mean(ratio):.0%}"
        print(line)

    print("\n교전별 (①본인 시점 / ②교전 카메라): 담긴 킬, 최대 체력바")
    for f in fights:
        ids = [i for i, k in enumerate(kills) if any(k is q for q in f.kills)]
        clip = next((c for c in every if c["label"] == f.fight_id), None)
        cells = []
        for c in (own[0] if own else None, clip):
            if c is None:
                cells.append("-")
                continue
            sid = c["session_id"]
            n = sum(on_screen(paths[sid], kills[i], shift) for i in ids)
            cells.append(f"{n}/{len(ids)} 막대{max((seen[sid].get(i, 0) for i in ids), default=0)}")  # fmt: skip
        print(f.fight_id, f"{f.start_ms // 60000}:{f.start_ms // 1000 % 60:02d}", f"{len(f.people)}명",
              "본인O" if a.me in f.people else "본인X", " / ".join(cells))  # fmt: skip


def _fight_of(fights, kill):
    return next(f for f in fights if any(k is kill for k in f.kills))


if __name__ == "__main__":
    main()

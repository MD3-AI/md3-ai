"""녹화 세션에서 한타(교전) 프레임을 뽑아 저장하는 명령 (Role A).

하는 일:
1. game_events.jsonl 의 챔피언 처치를 15초 안에 이어진 것끼리 교전으로 묶는다.
2. 교전마다 첫 처치 10초 전 ~ 마지막 처치 3초 후를 0.5초 간격으로 뽑는다.
   (게임 시각 → 영상 시각 변환은 recording/timeline.py 의 시간 맞추기 결과를 쓴다)
3. 프레임(JPG)·목록(frames.csv)·요약(manifest.json)을 저장한다.
   --detect 를 주면 지금의 규칙 체력바 탐지기를 돌려 프레임마다 찾은 수를 적는다 (실패 분류용).

예시:
  python scripts/extract_fight_frames.py <artifact_root>/recordings/rec_... --detect
  python scripts/extract_fight_frames.py <세션 폴더> --min-kills 2 --dry-run   # 한타만, 개수만 확인

결과 위치 (기본): <artifact_root>/vision/fight_frames/<session_id>/
  세션 폴더가 <artifact_root>/recordings/<session_id> 이므로 artifact_root 는 세션 폴더에서 계산한다.

주의: 프레임에는 다른 플레이어 닉네임이 보일 수 있다. 로컬에만 두고 커밋·공유하지 않는다.
학습 사용은 docs/vision/YOLO_MICRO_PLAN.md 2절 결정(배포 없는 로컬 개발 학습)을 따른다.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chronos.recording.session_format import (
    SESSION_FILE,
    RecordingSession,
)
from chronos.recording.timeline import SessionTimeline
from chronos.vision.fight_frames import (
    FightParams,
    group_fights,
    plan_frames,
    read_kills,
)
from chronos.vision.frames import iter_frames_at

TOOL_VERSION = "fight-frames-0.1"
CSV_FIELDS = [
    "file", "fight_id", "game_time_ms", "requested_video_time_ms", "video_time_ms",
    "rel_first_kill_ms", "phase", "status", "hp_bars_self", "hp_bars_ally", "hp_bars_enemy",
]  # fmt: skip


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="녹화 세션에서 한타 프레임 뽑기")
    p.add_argument("session", type=Path, help="세션 폴더 (rec_...)")
    p.add_argument(
        "--out",
        type=Path,
        help="저장 폴더 (기본 <artifact_root>/vision/fight_frames/<세션>)",
    )
    p.add_argument(
        "--before", type=float, default=10.0, help="첫 처치 전 몇 초 (기본 10)"
    )
    p.add_argument(
        "--after", type=float, default=3.0, help="마지막 처치 후 몇 초 (기본 3)"
    )
    p.add_argument("--step", type=float, default=0.5, help="간격 초 (기본 0.5)")
    p.add_argument(
        "--merge-gap",
        type=float,
        default=15.0,
        help="이 초 안의 처치는 한 교전 (기본 15)",
    )
    p.add_argument(
        "--min-kills",
        type=int,
        default=1,
        help="처치가 이보다 적은 교전은 건너뜀 (2 = 한타만)",
    )
    p.add_argument("--png", action="store_true", help="JPG 대신 PNG (용량 큼)")
    p.add_argument(
        "--detect", action="store_true", help="규칙 체력바 탐지기 결과 수를 같이 적기"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="저장하지 않고 교전·프레임 수만 출력"
    )
    p.add_argument(
        "--allow-unaligned", action="store_true", help="시간 맞추기가 안 된 세션도 진행"
    )
    return p.parse_args(argv)  # fmt: skip


def _ms(sec: float) -> int:
    return round(sec * 1000)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    sdir: Path = args.session.resolve()
    session = RecordingSession.from_dict(
        json.loads((sdir / SESSION_FILE).read_text(encoding="utf-8"))
    )
    sync = session.sync
    if sync.status.value != "aligned" and not args.allow_unaligned:
        print(
            f"중단: 시간 맞추기 상태가 {sync.status.value} 입니다. "
            "python -m chronos.recording.timeline <세션> --hud-clock --write 를 먼저 실행하세요 "
            "(그래도 진행하려면 --allow-unaligned)."
        )
        return 2
    if sync.video_delay_ms is None:
        print(
            "주의: 영상 시작 지연을 재지 않았습니다 (0 으로 계산, 최대 수 초 어긋날 수 있음)."
        )

    params = FightParams(
        before_ms=_ms(args.before),
        after_ms=_ms(args.after),
        step_ms=_ms(args.step),
        merge_gap_ms=_ms(args.merge_gap),
        min_kills=args.min_kills,
    )
    tl = SessionTimeline.load(sdir)
    fights = group_fights(read_kills(sdir), params)
    plan = plan_frames(fights, tl, params)
    print(f"세션 {session.session_id}: 교전 {len(fights)}개, 프레임 {len(plan)}장 예정")
    for f in fights:
        s = f.summary()
        print(
            f"  {s['fight_id']}: 처치 {s['kills']} · 게임 {s['first_kill_game_ms'] / 1000:.1f}"
            f"~{s['last_kill_game_ms'] / 1000:.1f}초 · 죽은 쪽 {s['victims_by_team']}"
        )
    if args.dry_run or not plan:
        return 0

    out: Path = (
        args.out or sdir.parent.parent / "vision" / "fight_frames" / session.session_id
    )
    out.mkdir(parents=True, exist_ok=True)
    ext = "png" if args.png else "jpg"
    write_opts = [] if args.png else [cv2.IMWRITE_JPEG_QUALITY, 95]
    my_team = (
        session.game.player_team
    )  # 기록용 (본인 시점은 색만으로 나/아군/적을 안다)
    detect = None
    if args.detect:
        from functools import partial

        from chronos.vision.health_bars import detect_health_bars

        # 녹화는 본인 시점: 나 초록, 아군 파랑, 적 빨강
        detect = partial(detect_health_bars, scheme="pov")

    # 영상 시각 없는 요청(시간 맞추기 범위 밖)은 영상에서 읽지 않는다
    readable = [r for r in plan if r.video_time_ms is not None]
    frames = iter_frames_at(sdir / Path(session.video.relative_path).name,
                            [r.video_time_ms for r in readable])  # fmt: skip
    rows, saved = [], 0
    by_req = iter(readable)
    for r in plan:
        row = {
            "file": "", "fight_id": r.fight_id, "game_time_ms": r.game_time_ms,
            "requested_video_time_ms": r.video_time_ms, "video_time_ms": "",
            "rel_first_kill_ms": r.rel_first_kill_ms, "phase": r.phase,
            "status": "no_video_time", "hp_bars_self": "", "hp_bars_ally": "", "hp_bars_enemy": "",
        }  # fmt: skip
        if r.video_time_ms is not None:
            assert next(by_req) is r
            f = next(frames)
            row["status"] = f.status
            row["video_time_ms"] = "" if f.video_time_ms is None else f.video_time_ms
            if f.ok:
                name = f"{r.fight_id}/{r.fight_id}_g{r.game_time_ms:08d}.{ext}"
                (out / r.fight_id).mkdir(exist_ok=True)
                cv2.imwrite(str(out / name), f.image, write_opts)
                row["file"] = name
                saved += 1
                if detect is not None:
                    bars = detect(f.image)
                    for side in ("self", "ally", "enemy"):
                        row[f"hp_bars_{side}"] = sum(b.side == side for b in bars)
        rows.append(row)

    with (out / "frames.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)
    manifest = {
        "tool_version": TOOL_VERSION,
        "created_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "session_id": session.session_id,  # 학습·평가 나누기는 이 값(경기) 단위로
        "recording_format": session.schema_version,
        "video_sha256": session.video.sha256,
        "video_size": [session.video.width, session.video.height],
        "player_team": my_team,
        "sync": {
            "status": sync.status.value,
            "game_time_offset_ms": sync.game_time_offset_ms,
            "fit_residual_ms_p95": sync.fit_residual_ms_p95,
            "video_delay_ms": sync.video_delay_ms,
            "video_delay_source": sync.video_delay_source,
        },
        "params": vars(params),
        "fights": [f.summary() for f in fights],
        "frames_planned": len(plan),
        "frames_saved": saved,
        "rule_detector": "vision.health_bars scheme=pov (본인 시점 색 v1)" if detect else None,
        "data_policy": {
            "capture_mode": "pov_recording",
            "contains_third_party_info": True,
            "share_allowed": False,
            "training_basis": "docs/vision/YOLO_MICRO_PLAN.md 2절 (배포 없는 로컬 개발 학습)",
        },
    }  # fmt: skip
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"저장: {saved}장 → {out}")
    if detect is not None:
        found = [r for r in rows if r["hp_bars_self"] != ""]
        n = max(1, len(found))
        with_self = sum(1 for r in found if r["hp_bars_self"])
        print(
            f"규칙 체력바 탐지 (프레임 {len(found)}장): 내 체력바 찾음 {with_self / n:.0%}, "
            f"평균 아군 {sum(r['hp_bars_ally'] for r in found) / n:.2f}개, "
            f"적 {sum(r['hp_bars_enemy'] for r in found) / n:.2f}개"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

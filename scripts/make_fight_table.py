"""교전마다 '첫 킬 10초 전까지 알 수 있던 것'과 결과를 한 줄로 정리한다 (A 실험용).

API 칸: 첫 킬 10초 전 이하의 마지막 1분 기록 (골드·레벨·위치) → 최대 1분 낡은 값이다.
화면 칸: `--plan fights` 영상에서 모델이 읽은 체력바 수와 남은 체력 (모델 추정).
결과 칸: 그 교전의 킬 수. **판단 근거 칸과 섞지 않는다.**

주의: 어느 교전을 찍고 누구에게 카메라를 붙일지는 결과를 보고 정했다. 화면 칸을 그대로 학습에
쓰면 미래 정보가 섞일 수 있으므로, 이 표는 값이 제대로 읽히는지 보는 용도다.

사용: python scripts/make_fight_table.py --timeline tl.json --me 8 --fights-plan P.json --model hp_bars.onnx --out table.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median

from chronos.paths import artifact_root
from chronos.recording.replay_plan import group_by_place, read_timeline
from chronos.recording.timeline import SessionTimeline
from chronos.vision.frames import iter_frames_at
from chronos.vision.onnx_health_bars import OnnxScreenBarDetector, read_fill

LEAD_MS = 10_000
NEAR = 4_500
# 리플레이 화면은 막대 색이 팀 색이다: 모델의 enemy = 빨강, ally = 파랑
TEAM_OF_SIDE = {"enemy": "red", "ally": "blue"}
# 영상은 첫 킬 10초 전부터 시작하고, 처음 1~2초는 카메라를 붙이는 중이다
EARLY, LATE = (8_000, 7_000, 6_000), (3_000, 2_000, 1_000)


def screen(detector, session: Path, first_kill_ms: int, backs) -> dict:
    line = SessionTimeline.load(session)
    times = [line.video_ms(first_kill_ms - b) for b in backs]
    counts = {"red": [], "blue": []}
    hp = {"red": [], "blue": []}
    for f in iter_frames_at(
        session / "video.webm", sorted(t for t in times if t is not None)
    ):
        if not f.ok:
            continue
        seen = {"red": 0, "blue": 0}
        for bar in detector.detect(f.image):
            team = TEAM_OF_SIDE.get(bar.side)
            if team is None:
                continue
            seen[team] += 1
            fill = read_fill(f.image, bar.box)
            if fill is not None:
                hp[team].append(fill)
        for t, n in seen.items():
            counts[t].append(n)
    return {
        t: (max(counts[t], default=None), round(100 * median(hp[t])) if hp[t] else None)
        for t in counts
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--timeline", type=Path, required=True)
    p.add_argument("--me", type=int, required=True)
    p.add_argument("--fights-plan", type=Path, required=True)
    p.add_argument("--model", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()

    frames = json.loads(a.timeline.read_text(encoding="utf-8"))["frames"]
    fights = {f.fight_id: f for f in group_by_place(*read_timeline(frames))}
    clips = json.loads(a.fights_plan.read_text(encoding="utf-8"))["clips"]
    detector = OnnxScreenBarDetector(a.model)
    ours, theirs = ("red", "blue") if a.me > 5 else ("blue", "red")
    rows = []
    for c in clips:
        f = fights[c["label"]]
        cut = f.start_ms - LEAD_MS
        api = max(
            (x for x in frames if x["timestamp"] <= cut), key=lambda x: x["timestamp"]
        )
        people = {int(k): v for k, v in api["participantFrames"].items()}
        first = f.kills[0]

        def total(key, team, people=people):
            return sum(v[key] for i, v in people.items() if (i > 5) == (team == "red"))

        def near(team, people=people, first=first):
            return sum(
                math.dist((v["position"]["x"], v["position"]["y"]), (first.x, first.y))
                <= NEAR
                for i, v in people.items()
                if (i > 5) == (team == "red")
            )

        def won(team, f=f):  # 상대 팀이 죽은 수
            return sum((k.victim > 5) != (team == "red") for k in f.kills)

        session = artifact_root() / "recordings" / c["session_id"]
        early, late = (
            screen(detector, session, f.start_ms, backs) for backs in (EARLY, LATE)
        )
        mine, lost = won(ours), won(theirs)
        rows.append({
            "교전": f"{f.start_ms // 60000}:{f.start_ms // 1000 % 60:02d}",
            "API_몇초전기록": (f.start_ms - api["timestamp"]) // 1000,
            "API_골드차": total("totalGold", ours) - total("totalGold", theirs),
            "API_레벨합차": total("level", ours) - total("level", theirs),
            "API_근처_우리": near(ours), "API_근처_상대": near(theirs),
            "화면8초전_우리": early[ours][0], "화면8초전_상대": early[theirs][0],
            "화면8초전_체력_우리": early[ours][1], "화면8초전_체력_상대": early[theirs][1],
            "화면3초전_우리": late[ours][0], "화면3초전_상대": late[theirs][0],
            "화면3초전_체력_우리": late[ours][1], "화면3초전_체력_상대": late[theirs][1],
            "결과_참여인원": len(f.people), "결과_우리킬": mine, "결과_상대킬": lost,
            "결과": "이김" if mine > lost else "짐" if mine < lost else "비김",
        })  # fmt: skip
        print(*rows[-1].values(), sep=" | ", flush=True)
    with a.out.open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.DictWriter(fp, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()

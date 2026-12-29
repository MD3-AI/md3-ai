"""리플레이에서 필요한 장면만 짧은 영상으로 잘라 둔다. 경기를 처음부터 틀지 않는다.

장면 시각으로 바로 이동해 게임 자체 녹화(Replay API)로 그 구간만 저장한다. 이 PC에서 사람이
볼 때만 쓰고 판정과 학습에는 쓰지 않는다. 팀 시야 키가 들어갔는지는 확인하지 않는다.
"""

import json
import re
import shutil
from collections.abc import Callable
from pathlib import Path

from chronos.paths import artifact_root
from chronos.recording.lcu import Participant
from chronos.recording.replay_mode import SILENT_LIMIT_S, ReplayRecorder

INDEX = "clips.json"
SIDES = ("blue", "red")  # 챔피언 대신 팀이면 자동 연출 카메라로 싸움을 비춘다
JOIN_MS = 3000  # 이만큼 가까운 장면은 한 영상으로 잇는다
NAME = re.compile(r"[a-z0-9]{1,30}_[0-9]{1,8}\.webm")


def folder(mid: str) -> Path:
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        raise ValueError(mid)
    return artifact_root() / "scene_clips" / mid


def saved_clips(mid: str) -> list[dict]:
    try:
        rows = json.loads((folder(mid) / INDEX).read_text(encoding="utf-8"))
        return [r for r in rows if clip_file(mid, r["file"])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def clip_file(mid: str, name: str) -> Path | None:
    if not NAME.fullmatch(name):
        return None
    path = folder(mid) / name
    return path if path.is_file() and path.stat().st_size else None


def merge(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(windows):
        if out and a <= out[-1][1] + JOIN_MS:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def missing(mid: str, champion: str, windows: list[tuple[int, int]]):
    """이 챔피언(또는 팀)을 비춘 영상이 아직 없는 장면."""
    have = [c for c in saved_clips(mid) if c["champion"] == champion]
    return merge(
        [
            (a, b)
            for a, b in windows
            if not any(
                min(b, c["end_ms"]) - max(a, c["start_ms"]) >= (b - a) * 0.6
                for c in have
            )
        ]
    )


def _follow(recorder: ReplayRecorder, champion: str) -> Participant:
    if champion in SIDES:
        return Participant(0, 0, "", "", champion, False)
    for p in recorder.api.player_list():
        alias = str(p.get("rawChampionName", "")).split("_")[-1]
        if alias.lower() == champion:
            team = {"ORDER": "blue", "CHAOS": "red"}.get(p.get("team"), "unknown")
            return Participant(0, 0, alias, alias, team, False)
    raise RuntimeError("리플레이에서 이 챔피언을 찾지 못했습니다.")


def _record(
    recorder: ReplayRecorder,
    work: Path,
    start_s: float,
    end_s: float,
    who: Participant,
    target: tuple[str | None, str | None],
) -> Path:
    api = recorder.api
    # 녹화를 시작한 직후에는 죽어 있어도 잠깐 살아 있다고 나온다 → 먼저 확인한다
    auto = not who.champion_alias
    following = not auto and recorder._followed_dead(who) is not True
    # 720p 는 화면 시계를 읽어 시각을 맞출 수 있는 가장 작은 크기다
    rec = api.start_recording(str(work), start_s, end_s, width=1280, height=720)
    if not rec or not rec.get("recording"):
        raise RuntimeError("장면 녹화를 시작하지 못했습니다.")
    # 2026-12-29 실측: 녹화를 시작하면 선택한 챔피언이 풀려 카메라가 멈춘다 → 그 뒤에 붙인다
    if following:
        recorder._lock_camera(who, target)
    else:
        recorder.press("D")  # 죽어 있으면 따라갈 수 없어 자동 연출 카메라로 본다
    api.set_playback(paused=False, speed=1.0)
    waited = silent = 0.0
    while waited < end_s - start_s + SILENT_LIMIT_S:
        recorder.sleep(0.5)
        waited += 0.5
        now = api.playback()
        silent = silent + 0.5 if now is None else 0.0
        if silent >= SILENT_LIMIT_S:
            raise RuntimeError("장면을 녹화하는 중에 리플레이가 닫혔습니다.")
        if now and (
            now.time_s >= end_s or (api.recording() or {}).get("recording") is False
        ):
            break
        if auto:
            continue
        if not following:
            following = recorder._followed_dead(who) is False
            if following:
                recorder._lock_camera(who, target)
        elif now and not recorder._camera_on(target):
            recorder._lock_camera(who, target)
    api.set_playback(paused=True)
    if (api.recording() or {}).get("recording"):
        api.stop_recording()
    video = recorder._collect_video(work)
    if video is None:
        raise RuntimeError("녹화한 장면 파일을 찾지 못했습니다.")
    return video


def _offset(path: Path, start_ms: int) -> tuple[int, bool]:
    """영상 시각 = 경기 시각 + offset. 화면 시계를 읽었으면 그 값을 쓴다."""
    from chronos.vision.clip_clock import clip_spans

    spans = clip_spans(path)
    if spans and abs(spans[0].offset * 1000 + start_ms) < 5000:
        return round(spans[0].offset * 1000), spans[0].verified
    return -start_ms, False


def cut(
    recorder: ReplayRecorder,
    mid: str,
    scenes: list[tuple[str, int, int]],
    *,
    progress: Callable[[int, int], None] = lambda done, total: None,
    stopped: Callable[[], bool] = lambda: False,
    offset: Callable[[Path, int], tuple[int, bool]] = _offset,
) -> int:
    """장면을 앞에서부터 차례로 녹화한다. 하나 끝날 때마다 저장해 중간에 끊겨도 남는다."""
    people = {c: _follow(recorder, c) for c, _, _ in scenes}
    # 뒤로 이동하면 팀 시야가 풀리므로 팀별로 묶어 앞에서부터 찍는다
    scenes = sorted(scenes, key=lambda s: (people[s[0]].team, s[1]))
    team = None
    out = folder(mid)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "work"
    recorder.api.set_playback(paused=True)
    done = 0
    try:
        for champion, start, end in scenes:
            if stopped():
                break
            progress(done, len(scenes))
            who = people[champion]
            if who.team != team and who.team in SIDES:
                team = who.team
                recorder.set_fog(team)
                recorder.sleep(2)
            shutil.rmtree(work, ignore_errors=True)
            work.mkdir()
            recorder._seek(start / 1000)
            if who.team in SIDES:
                recorder.refresh_fog(who.team)
            now = recorder.api.playback()
            if now is None:
                raise RuntimeError("리플레이가 응답하지 않습니다.")
            begin = round(now.time_s * 1000)
            stop = min(end / 1000, now.length_s)
            if stop - now.time_s < 1:
                continue
            target = recorder._camera_target(who)
            video = _record(recorder, work, now.time_s, stop, who, target)
            path = out / f"{champion}_{start}.webm"
            video.replace(path)
            shift, verified = offset(path, begin)
            row = {
                "file": path.name,
                "champion": champion,
                "start_ms": -shift,
                "end_ms": round(stop * 1000),
                "offset_ms": shift,
                "verified": verified,
            }
            rows = [r for r in saved_clips(mid) if r["file"] != path.name] + [row]
            temp = out / (INDEX + ".tmp")
            temp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
            temp.replace(out / INDEX)
            done += 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return done

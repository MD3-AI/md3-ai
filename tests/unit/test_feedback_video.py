"""피드백 영상 시험 (합성 자료만 사용)."""

import shutil
import subprocess

import numpy as np
import pytest

from chronos.recording.feedback_video import facts, make_sound, pick_deaths, render
from chronos.recording.timeline import SessionTimeline

ADVICE = {"do": "물러나기", "record": "", "when": "길이 있을 때", "pro": "살 수 있음", "con": "자리를 내줌"}  # fmt: skip


def death(ms, hp, advice, fallen=()):
    return {"ms": ms, "decision_ms": ms - 4000, "killer": "적", "helpers": 1,
            "hp": hp, "fallen_allies": list(fallen), "advice": [ADVICE] * advice}  # fmt: skip


def test_scenes_with_more_evidence_come_first():
    rows = [death(9000, 90, 0), death(20_000, 40, 1), death(30_000, 30, 2), death(40_000, 10, 1)]  # fmt: skip
    # 조언할 근거가 없는 장면은 빼고, 고른 뒤에는 시간 순
    assert [d["ms"] for d in pick_deaths(rows, 2)] == [30_000, 40_000]
    assert facts(death(9000, None, 1, ["팀"])) == [
        "내 체력은 기록이 없어 모름",
        "직전에 먼저 쓰러진 아군: 팀",
    ]


def test_film_always_has_sound():
    quiet = make_sound(300, [], [(30, "상황"), (90, "멈춤"), (200, "실제 결과")])
    assert quiet.shape == (480_000, 2) and 0.01 < np.abs(quiet).max() < 1
    # 높은 소리(1kHz 위)는 거의 없어야 한다: 삐 하고 들리지 않게
    power = np.abs(np.fft.rfft(quiet[:, 0])) ** 2
    assert power[10_000:].sum() < 0.05 * power.sum()
    # 게임 소리가 있으면 그것만 쓴다
    real = make_sound(300, [(30, np.full((4800, 2), 0.2, np.float32))], [(90, "멈춤")])
    assert np.count_nonzero(real[:, 0]) == 4800


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg 없음")
def test_film_stops_before_the_death(tmp_path):
    src = tmp_path / "video.mp4"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=10:d=16",
         "-c:v", "libx264", str(src)], check=True)  # fmt: skip
    line = SessionTimeline.from_pairs([(t, t) for t in range(0, 16_000, 1000)])
    review = {"champion": "가", "deaths": [death(12_000, 20, 1)], "patterns": []}
    asked = []

    def look(ms):
        asked.append(ms)
        return [{"side": "us", "me": True, "x": 0.5, "y": 0.5, "width": 0.05, "hp": 0.2}]  # fmt: skip

    out = render(src, review, line, tmp_path / "out", "ffmpeg", look=look)
    assert asked == [8000]  # 판단 시점의 화면만 잰다
    assert [p.name for p in out.parent.iterdir()] == ["feedback.mp4"]
    nothing = {**review, "deaths": [death(12_000, 90, 0)]}
    assert render(src, nothing, line, tmp_path / "none", "ffmpeg") is None

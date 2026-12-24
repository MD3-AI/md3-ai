"""녹화 세션의 시간 맞추기: 게임 시각 ↔ 영상 시각.

쉬운 설명:
- 녹화 중 1초마다 Live Client 에서 "지금 게임 몇 분 몇 초" 를 받아 적었다 (game_time 줄).
- 그 줄에는 녹화기 시계(t_ms)도 같이 있으니, 영상 시각 = t_ms - 영상 시작 시각 이다.
- 게임 시계와 영상 시계는 같은 속도로 흐르므로 둘의 차이(offset)는 거의 일정하다.
  game_time_ms ≈ video_time_ms + offset
- 차이가 갑자기 바뀌면(일시정지, 재접속 등) 구간을 나눠 구간마다 따로 맞춘다.

제한:
- 게임 시각을 받는 데 걸린 시간(수십 ms)만큼 offset 이 조금 밀릴 수 있다.
- 영상 프레임이 빠지지 않았다는 가정(video_time = t_ms - 시작)은 그대로다.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

from chronos.recording.session_format import (
    CLOCK_FILE,
    GAME_EVENTS_FILE,
    SESSION_FILE,
    RecordingSession,
    iter_jsonl,
)
from chronos.schemas.contracts import SyncStatus

# 이 이상 차이가 한 번에 바뀌면 다른 구간으로 본다 (일시정지·재접속)
SEGMENT_JUMP_MS = 1500
# 잔차 p95 가 이 이하이고 구간이 하나면 aligned
ALIGNED_RESIDUAL_MS = 250.0
# 맞추기에 필요한 최소 기준점 수
MIN_POINTS = 3


@dataclass(frozen=True)
class Segment:
    """offset 이 일정한 한 구간."""

    offset_ms: float  # game_time_ms - video_time_ms
    video_start_ms: int
    video_end_ms: int
    game_start_ms: int
    game_end_ms: int
    points: int
    residual_ms_p95: float


@dataclass
class SessionTimeline:
    """세션 하나의 시간 변환기. load() 로 만든다."""

    video_start_t_ms: int  # 영상 0초의 녹화기 시각 (시작 지연을 더한 값)
    segments: list[Segment] = field(default_factory=list)
    source: str = "none"  # game_events / clock / none
    points: int = 0

    # ---- 만들기

    @classmethod
    def load(cls, session_dir: Path) -> SessionTimeline:
        session = RecordingSession.from_dict(
            json.loads((session_dir / SESSION_FILE).read_text(encoding="utf-8"))
        )
        return cls.from_files(
            session_dir,
            session.video.video_start_t_ms,
            video_delay_ms=session.sync.video_delay_ms or 0.0,
        )

    @classmethod
    def from_files(
        cls, session_dir: Path, video_start_t_ms: int, *, video_delay_ms: float = 0.0
    ) -> SessionTimeline:
        """video_delay_ms: 영상 0초가 video_start_t_ms 보다 늦게 시작한 정도 (hud_clock 으로 잼).

        영상 시각 = t_ms - (video_start_t_ms + video_delay_ms).
        """
        origin = video_start_t_ms + round(video_delay_ms)
        delay = origin - video_start_t_ms
        # 1초 간격 game_time 줄이 있으면 그걸 쓰고, 없으면 10초 간격 clock 기준점
        pairs: list[tuple[int, int]] = []  # (video_ms, game_ms)
        source = "none"
        ge = session_dir / GAME_EVENTS_FILE
        if ge.is_file():
            for _, raw in iter_jsonl(ge):
                if (
                    raw.get("kind") == "game_time"
                    and raw.get("game_time_ms") is not None
                ):
                    v = int(raw["t_ms"]) - origin
                    if v >= 0:
                        pairs.append((v, int(raw["game_time_ms"])))
            source = "game_events" if pairs else source
        if not pairs:
            ck = session_dir / CLOCK_FILE
            if ck.is_file():
                pairs = [
                    (int(r["video_time_ms"]) - delay, int(r["game_time_ms"]))
                    for _, r in iter_jsonl(ck)
                ]
                source = "clock" if pairs else source
        return cls.from_pairs(pairs, origin, source=source)

    @classmethod
    def from_pairs(
        cls,
        pairs: list[tuple[int, int]],
        video_start_t_ms: int = 0,
        *,
        source: str = "pairs",
    ) -> SessionTimeline:
        pts = _drop_stalled(sorted(pairs))
        segs: list[list[tuple[int, int]]] = []
        for v, g in pts:
            off = g - v
            if segs and abs(off - _offset(segs[-1][-1])) <= SEGMENT_JUMP_MS:
                segs[-1].append((v, g))
            else:
                segs.append([(v, g)])
        return cls(
            video_start_t_ms=video_start_t_ms,
            segments=[_fit(s) for s in segs],
            source=source if pts else "none",
            points=len(pts),
        )

    # ---- 요약 (session.json sync 칸)

    @property
    def main_segment(self) -> Segment | None:
        return max(self.segments, key=lambda s: s.points, default=None)

    @property
    def sync_status(self) -> SyncStatus:
        main = self.main_segment
        if main is None:
            return SyncStatus.UNAVAILABLE
        if (
            len(self.segments) == 1
            and self.points >= MIN_POINTS
            and main.residual_ms_p95 <= ALIGNED_RESIDUAL_MS
        ):
            return SyncStatus.ALIGNED
        return SyncStatus.WARNING

    def sync_fields(self) -> dict[str, Any]:
        main = self.main_segment
        return {
            "status": self.sync_status.value,
            "game_time_offset_ms": None if main is None else round(main.offset_ms, 1),
            "fit_residual_ms_p95": None
            if main is None
            else round(max(s.residual_ms_p95 for s in self.segments), 1),
        }

    def warnings(self) -> list[str]:
        out = []
        if len(self.segments) > 1:
            out.append(
                f"시간 맞추기: 게임 시계가 {len(self.segments) - 1}번 끊겨 "
                f"{len(self.segments)}개 구간으로 나눠 맞춤 (일시정지·재접속 가능)"
            )
        if self.segments and self.points < MIN_POINTS:
            out.append(f"시간 맞추기: 기준점이 {self.points}개뿐이라 믿기 어려움")
        return out

    # ---- 변환

    def video_ms(self, game_ms: float) -> int | None:
        """게임 시각 → 영상 시각. 영상 범위 밖이면 None."""
        seg = self._segment_by(game_ms, lambda s: (s.game_start_ms, s.game_end_ms))
        if seg is None:
            return None
        v = round(game_ms - seg.offset_ms)
        return v if v >= 0 else None

    def game_ms(self, video_ms: float) -> int | None:
        """영상 시각 → 게임 시각. 게임 시작 전(로딩 화면 등)이면 None."""
        seg = self._segment_by(video_ms, lambda s: (s.video_start_ms, s.video_end_ms))
        if seg is None:
            return None
        g = round(video_ms + seg.offset_ms)
        return g if g >= 0 else None

    def t_ms_from_game(self, game_ms: float) -> int | None:
        """게임 시각 → 녹화기 시계(inputs.jsonl 등의 t_ms)."""
        v = self.video_ms(game_ms)
        return None if v is None else v + self.video_start_t_ms

    def game_ms_from_t(self, t_ms: float) -> int | None:
        """녹화기 시계(t_ms) → 게임 시각."""
        return self.game_ms(t_ms - self.video_start_t_ms)

    def _segment_by(self, x: float, rng: Any) -> Segment | None:
        if not self.segments:
            return None
        for s in self.segments:
            lo, hi = rng(s)
            if lo <= x <= hi:
                return s
        # 구간 사이·바깥이면 가장 가까운 구간으로 이어서 계산 (첫 기준점 전 1초 등)
        return min(
            self.segments, key=lambda s: min(abs(x - rng(s)[0]), abs(x - rng(s)[1]))
        )


def _offset(p: tuple[int, int]) -> int:
    return p[1] - p[0]


def _drop_stalled(pts: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """게임 시각이 멈춘 점은 모두 뺀다.

    로딩 화면에서는 gameTime 이 0 이나 10ms 로 수십 초 그대로이고, 일시정지 중에도 멈춘다.
    같은 값이 두 번 이상 나오면 그 값의 점은 전부 버린다 (첫 점도 믿을 수 없다).
    """
    seen: dict[int, int] = {}
    for _, g in pts:
        seen[g] = seen.get(g, 0) + 1
    out: list[tuple[int, int]] = []
    for v, g in pts:
        if g <= 0 or seen[g] > 1:
            continue
        if out and g <= out[-1][1]:
            continue  # 거꾸로 가는 값
        out.append((v, g))
    return out


def _p95(xs: list[float]) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, round(0.95 * (len(s) - 1)))]


def _fit(seg: list[tuple[int, int]]) -> Segment:
    # 기울기는 1 로 고정 (두 시계 모두 실제 시간). 튀는 값에 강하게 중앙값 사용.
    offs = [float(_offset(p)) for p in seg]
    off = median(offs)
    return Segment(
        offset_ms=off,
        video_start_ms=seg[0][0],
        video_end_ms=seg[-1][0],
        game_start_ms=seg[0][1],
        game_end_ms=seg[-1][1],
        points=len(seg),
        residual_ms_p95=_p95([abs(o - off) for o in offs]),
    )


# ---------------------------------------------------------------- 지난 세션 채우기


def apply_to_session(
    session_dir: Path,
    *,
    write: bool,
    hud_clock: bool = False,
    video_delay_ms: float | None = None,
) -> dict[str, Any]:
    """session.json 의 sync 칸을 계산해 채운다. write=False 면 결과만 돌려준다.

    hud_clock=True 면 화면 게임 시계로 영상 시작 지연을 잰다 (OpenCV 필요).
    video_delay_ms 를 주면 그 값을 손으로 정한 지연으로 쓴다.
    """
    path = session_dir / SESSION_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    session = RecordingSession.from_dict(data)
    start = session.video.video_start_t_ms
    delay = session.sync.video_delay_ms
    delay_source = session.sync.video_delay_source
    hud: dict[str, Any] | None = None
    if video_delay_ms is not None:
        delay, delay_source = float(video_delay_ms), "manual"
    elif hud_clock:
        video = session_dir / Path(session.video.relative_path).name
        delay, delay_source, hud = measure_delay(session_dir, video, start)
    tl = SessionTimeline.from_files(session_dir, start, video_delay_ms=delay or 0.0)
    fields = {
        **tl.sync_fields(),
        "video_delay_ms": delay,
        "video_delay_source": delay_source,
    }
    if write:
        data["sync"] = {**data["sync"], **fields}
        warns = [
            w
            for w in data.get("warnings", [])
            if not w.startswith("시간 맞추기:")
            # 지연을 쟀으면 '시작 시각 미측정' 경고(예전·지금 문구)는 지운다
            and not (delay is not None and _is_start_delay_warning(w))
        ]
        data["warnings"] = warns + tl.warnings() + delay_warnings(delay, hud)
        checked = RecordingSession.from_dict(data)  # 형식 검사 후 저장
        tmp = session_dir / (SESSION_FILE + ".tmp")
        tmp.write_text(
            json.dumps(checked.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)
    return {
        "session_dir": str(session_dir),
        "source": tl.source,
        "points": tl.points,
        "segments": len(tl.segments),
        **fields,
        **({"hud_clock": hud} if hud is not None else {}),
    }


def _is_start_delay_warning(w: str) -> bool:
    return w.startswith(
        ("영상 시작 지연 미측정", "video_start_t_ms = FFmpeg 프로세스 시작 시각")
    )


def measure_delay(
    session_dir: Path, video: Path, start: int
) -> tuple[float | None, str | None, dict[str, Any]]:
    """화면 게임 시계로 영상 시작 지연 재기. 실패하면 (None, None, 이유)."""
    from chronos.recording.hud_clock import measure_video_delay  # OpenCV 는 필요할 때만

    if not video.is_file():
        return None, None, {"note": "영상 없음", "checks": []}
    tl0 = SessionTimeline.from_files(session_dir, start)  # 지연 0 으로 예측
    r = measure_video_delay(video, tl0)
    info = {"note": r.note, "checks": r.checks, "layout": r.layout}
    if r.delay_ms is None:
        return None, None, info
    return r.delay_ms, "hud_clock", info


def delay_warnings(delay: float | None, hud: dict[str, Any] | None) -> list[str]:
    if hud is not None and delay is None:
        return [
            f"시간 맞추기: 화면 시계로 영상 시작 지연을 못 잼 ({hud['note']}), 0 으로 둠"
        ]
    return []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="녹화 세션 시간 맞추기 (sync 칸 채우기)")
    ap.add_argument("sessions", nargs="+", type=Path, help="세션 폴더 (rec_...)")
    ap.add_argument("--write", action="store_true", help="session.json 에 저장")
    ap.add_argument(
        "--hud-clock", action="store_true", help="화면 게임 시계로 영상 시작 지연 재기"
    )
    ap.add_argument(
        "--video-delay-ms", type=float, default=None, help="영상 시작 지연을 직접 지정"
    )
    args = ap.parse_args(argv)
    for d in args.sessions:
        r = apply_to_session(
            d,
            write=args.write,
            hud_clock=args.hud_clock,
            video_delay_ms=args.video_delay_ms,
        )
        print(json.dumps(r, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

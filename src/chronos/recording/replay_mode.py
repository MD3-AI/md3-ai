"""리플레이 모드 녹화: 끝난 경기를 리플레이로 틀어 한 팀 시야로 녹화한다 (Role A, Windows 전용).

흐름 (FUTURE_PLAN 결정 B · 10장):
1. LCU 로 최근 경기·참가자(챔피언·팀·나인지)를 본다. 볼 챔피언을 고른다 (기본: 나).
2. 리플레이가 없으면 다운로드, 그다음 '보기'로 게임을 연다 (LCU, 비공식 · 합의 필요).
3. Replay API 가 열리면: 처음으로 이동·정지 → 키 F1/F2 로 그 챔피언 팀 시야 → 카메라를 그 챔피언에 고정.
4. 게임 자체 녹화(Replay API `/replay/recording`, webm)를 켜고 1배속 재생.
5. 1초마다 Replay API 재생 시각을 `game_events.jsonl`(game_time) 에 적는다.
   리플레이에서는 Live Client 게임 시각이 화면 시계와 구간마다 약 3초 어긋나서 쓰지 않는다.
6. 끝나면 리플레이의 공식 이벤트를 이름 없이 저장하고, 화면 시계(replay 위치)로 영상 시작을 맞춘다.

시야 확인: 자동 확인 방법은 아직 없다 (미니맵 밝기 비교는 차이가 작아 보류).
사람이 화면을 보고 확인해 준 경우에만 `team_fog_replay`, 아니면 `unknown` 으로 남긴다.
`unknown`·`observer_replay` 는 학습·판단 근거로 쓰지 않는다 (AGENTS.md).

사용 (Windows, 롤 클라이언트가 켜져 있어야 함):
  python -m chronos.recording.replay_mode --list
  python -m chronos.recording.replay_mode --game-id 8518702934 [--follow LeeSin] [--fog-confirmed yes|no]
  python -m chronos.recording.replay_mode --game-id 8518702934 --plan missed [--show-plan]
    → 경기 기록에서 교전을 골라 이어서 찍는다 (`replay_plan`: self / fights / missed)
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chronos.paths import artifact_root
from chronos.recording import fog_check, replay_keys, replay_plan, video_stats
from chronos.recording.lcu import LcuClient, Participant
from chronos.recording.live_client import _player_map, sanitize_event
from chronos.recording.replay_api import Playback, ReplayApi
from chronos.recording.session_format import (
    CLOCK_FILE,
    FORMAT_VERSION,
    GAME_EVENTS_FILE,
    SESSION_FILE,
    RecordingSession,
    sha256_file,
)
from chronos.schemas.contracts import CaptureMode

RECORDER_VERSION = "replay-0.1"
VIDEO_NAME = "video.webm"
WAIT_DOWNLOAD_S = 180
WAIT_GAME_S = 240
# 2026-12-24: 로딩 직후 바로 이동·키 입력을 보내자 게임이 튕겼다(SentryHandleException).
# → 응답이 연속으로 안정될 때까지, 그리고 이동이 끝날 때까지 기다린 뒤 다음 단계로 간다.
SETTLE_POLLS = 3  # 연속 안정 응답 수 (2초 간격)
SETTLE_EXTRA_S = 5.0  # 안정 뒤 여유
WAIT_SEEK_S = 30
NEAR_END_S = 3.0  # 이만큼 끝에 가까우면 API 가 답을 안 해도 다 녹화된 것으로 본다
CAMERA_CHECK_MS = 2000  # 녹화 중 카메라 고정 확인 간격
SILENT_LIMIT_S = 20  # 녹화 중간에 API 가 이보다 오래 답이 없으면 닫힌 것으로 본다
# 2026-12-29: 0:00 우물에서 붙인 고정이 안 걸렸는데 선택 이름은 맞게 나와 3분 동안 우물만 찍혔다.
# → 카메라 좌표가 이만큼 그대로면 다시 붙인다 (실제로 서 있는 중이어도 해가 없다)
CAMERA_STILL_MS = 5_000
COLLECT_WAIT_S = 120  # 긴 영상은 게임이 파일을 닫는 데 오래 걸린다
CAMERA_PATH_FILE = (
    "camera_path.jsonl"  # 매초 카메라 위치 (교전이 화면에 있었는지 재는 용)
)
GAME_END_MARGIN_S = 3.0  # 경기 끝 화면으로 넘어가기 전에 멈춘다
END_MARGIN_S = 0.5  # 길이 - 이 값에 닿으면 끝으로 본다


@dataclass
class ReplayResult:
    session_dir: Path
    status: str
    warnings: list[str] = field(default_factory=list)


def choose_participant(people: list[Participant], follow: str = "me") -> Participant:
    """follow: 'me' 또는 챔피언 영문 이름(대소문자 무시) 또는 참가자 번호."""
    if follow == "me":
        me = [p for p in people if p.is_me]
        if not me:
            raise ValueError(
                "이 경기에서 로그인한 계정을 못 찾음 (--follow 로 챔피언 지정)"
            )
        return me[0]
    for p in people:
        if follow.lower() in (p.champion_alias.lower(), str(p.participant_id)):
            return p
    raise ValueError(f"참가자 없음: {follow}")


def capture_mode_for(fog_confirmed: bool | None, fog_team: str) -> CaptureMode:
    """사람 확인 결과 → 녹화 방식. 확인 전이면 unknown (학습 제외)."""
    if fog_confirmed is True and fog_team in ("blue", "red"):
        return CaptureMode.TEAM_FOG_REPLAY
    if fog_confirmed is False:
        return (
            CaptureMode.OBSERVER_REPLAY
        )  # 한 팀 시야가 아니었음 → 다 보였다고 보고 막는다
    return CaptureMode.UNKNOWN


class ReplayRecorder:
    def __init__(
        self,
        lcu: LcuClient,
        api: ReplayApi,
        *,
        root: Path | None = None,
        set_fog: Callable[[str], bool] = replay_keys.set_fog,
        refresh_fog: Callable[[str], bool] = replay_keys.refresh_fog,
        press: Callable[[str], bool] = lambda k: replay_keys.press(
            k, steal_focus=False
        ),
        close_game: Callable[[], bool] | None = replay_keys.close_game,
        check_fog: Callable[[Path], fog_check.FogCheck] = fog_check.check_video,
        measure_video: Callable[
            [Path], video_stats.VideoStats | None
        ] = video_stats.measure,
        clock_ms: Callable[[], int] = lambda: int(time.monotonic() * 1000),
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = print,
    ):
        self.lcu, self.api = lcu, api
        self.close_game = close_game  # None 이면 녹화 뒤 리플레이 창을 그대로 둔다
        self.check_fog, self.measure_video = check_fog, measure_video
        self.refresh_fog, self.press = refresh_fog, press
        self.root = root or artifact_root()
        self.set_fog, self.clock_ms, self.sleep, self.log = (
            set_fog,
            clock_ms,
            sleep,
            log,
        )

    # ---------------------------------------------------------------- 준비
    def _wait(
        self, check: Callable[[], Any], timeout_s: float, step_s: float = 2.0
    ) -> Any:
        waited = 0.0
        while waited <= timeout_s:
            got = check()
            if got:
                return got
            self.sleep(step_s)
            waited += step_s
        return None

    def open_replay(self, game_id: int) -> None:
        if self.api.playback() is not None:
            self.log("리플레이가 이미 열려 있음 (같은 경기인지 확인하세요)")
            return
        if self.api.game_running():
            # 2026-12-24: 리플레이가 열려 있는데 제어 API(/replay/*)가 없는 경우가 있었다
            raise RuntimeError(
                "게임 창은 열려 있는데 리플레이 제어(Replay API)가 안 됨. "
                "리플레이 창을 닫고 다시 실행하세요"
            )
        state = self.lcu.replay_state(game_id)
        if state in ("download", ""):
            self.log("리플레이 다운로드…")
            self.lcu.download_replay(game_id)
            state = self._wait(
                lambda: (
                    (s := self.lcu.replay_state(game_id))
                    not in ("download", "downloading", "")
                    and s
                ),
                WAIT_DOWNLOAD_S,
            )
        if state != "watch":
            raise RuntimeError(
                f"리플레이를 볼 수 없음 (상태: {state}). 패치가 바뀌었거나 만료됐을 수 있음"
            )
        self.log("리플레이 실행…")
        self.lcu.watch_replay(game_id)
        if self._wait(self.api.playback, WAIT_GAME_S) is None:
            raise RuntimeError(
                "Replay API 가 열리지 않음 (game.cfg 의 EnableReplayApi=1 확인)"
            )
        # 리플레이는 뜨자마자 저절로 재생된다 → 바로 멈추고, 설정은 멈춘 상태에서 끝낸다
        self.api.set_playback(paused=True)
        self._wait_stable()

    def _wait_stable(self, timeout_s: float = 60.0) -> None:
        """playback 이 연속 SETTLE_POLLS 번 정상(이동 중 아님)일 때까지 기다린다."""
        good, waited = 0, 0.0
        while good < SETTLE_POLLS:
            if waited > timeout_s:
                raise RuntimeError(
                    "리플레이 화면이 안정되지 않음 (게임이 튕겼을 수 있음)"
                )
            pb = self.api.playback()
            good = good + 1 if (pb is not None and not pb.seeking) else 0
            self.sleep(2.0)
            waited += 2.0
        self.sleep(SETTLE_EXTRA_S)

    # ---------------------------------------------------------------- 카메라
    # 2026-12-24 실측: 리플레이 기본 카메라는 자동 연출이라 API 로 고른 챔피언도 몇 초 뒤
    # 풀려 하이라이트를 따라 다른 캐릭터로 옮겨 다녔다(`focus` 모드는 한 자리에 멈춤, `tps`
    # 는 튕김). 관전 단축키대로 수동 카메라(S) 에서 선수 키를 두 번 누르니 20초 동안 한 번도
    # 안 풀렸다. 선수 키 순서 = Live Client 선수 목록의 팀 안 순서 (블루 1~5, 레드 Q~T).
    def _camera_target(self, who: Participant) -> tuple[str | None, str | None]:
        """(선수 키, 확인용 이름). 이름은 메모리에서 비교만 하고 저장·출력하지 않는다."""
        team_raw = {"blue": "ORDER", "red": "CHAOS"}.get(who.team)
        mates = [p for p in self.api.player_list() if p.get("team") == team_raw]
        for i, p in enumerate(mates[:5]):
            raw = str(p.get("rawChampionName", ""))
            if raw.split("_")[-1].lower() == who.champion_alias.lower():
                name = p.get("riotIdGameName") or p.get("summonerName")
                return replay_keys.PLAYER_KEYS[who.team][i], name
        return None, None

    def _camera_on(self, target: tuple[str | None, str | None]) -> bool:
        r = self.api.render() or {}
        sel = r.get("selectionName") or ""
        name = target[1]
        return bool(sel) and (name is None or sel == name)

    def _followed_dead(self, who: Participant) -> bool | None:
        """따라가는 챔피언이 지금 죽어 있는지 (Live Client 선수 목록, 리플레이에서도 답함)."""
        team_raw = {"blue": "ORDER", "red": "CHAOS"}.get(who.team)
        for p in self.api.player_list():
            raw = str(p.get("rawChampionName", ""))
            if (
                p.get("team") == team_raw
                and raw.split("_")[-1].lower() == who.champion_alias.lower()
            ):
                return bool(p.get("isDead"))
        return None

    @staticmethod
    def _camera_line(
        ge: Any, t: int, g: int, *, follow: bool, reason: str, sent: bool
    ) -> None:
        """카메라가 바뀐 때 (follow=false 구간 영상은 고른 챔피언 화면이 아님)."""
        line = {
            "t_ms": max(0, t),
            "kind": "camera",
            "game_time_ms": g,
            "payload": {"follow": follow, "reason": reason, "key_sent": sent},
        }
        ge.write(json.dumps(line) + "\n")

    def _lock_camera(
        self, who: Participant, target: tuple[str | None, str | None]
    ) -> bool:
        key = target[0]
        if key is not None and self.press("S"):  # 수동 카메라
            self.sleep(0.3)
            self.press(key)
            self.sleep(0.15)
            self.press(key)  # 두 번 = 계속 따라가기
            self.sleep(0.8)
            if self._camera_on(target):
                return True
        # 키를 못 보냈으면(창이 앞이 아님) API 로라도 붙인다 (몇 초 뒤 풀릴 수 있음)
        return self.api.attach_camera(who.champion_alias)

    def _seek(self, time_s: float) -> Playback:
        """time_s 로 이동(멈춤)하고, 이동이 끝날 때까지 기다린다."""
        self.api.set_playback(time=float(time_s), paused=True, speed=1.0)
        waited = 0.0
        while waited <= WAIT_SEEK_S:
            self.sleep(1.0)
            waited += 1.0
            pb = self.api.playback()
            if pb is not None and not pb.seeking and abs(pb.time_s - time_s) < 2.0:
                self.sleep(2.0)  # 이동 직후 다시 스폰되는 동안 여유
                return pb
        raise RuntimeError(
            "구간 이동이 끝나지 않음 (게임이 튕겼을 수 있음 — 롤 로그 확인)"
        )

    # ---------------------------------------------------------------- 녹화
    def run(
        self,
        game_id: int,
        follow: str = "me",
        *,
        fog_confirmed: bool | None = None,
        start_s: float = 0.0,
        end_s: float | None = None,
    ) -> ReplayResult:
        """start_s~end_s(게임 초) 구간을 녹화한다. end_s=None 이면 끝까지."""
        people = self.lcu.participants(game_id)
        who = choose_participant(people, follow)
        self.log(
            f"볼 챔피언: {who.champion_name}({who.champion_alias}) · {who.team} 팀 · 나={who.is_me}"
        )
        self.open_replay(game_id)
        return self._record(game_id, who, fog_confirmed, start_s, end_s, close=True)

    def run_clips(
        self, game_id: int, clips: list[replay_plan.Clip]
    ) -> list[tuple[replay_plan.Clip, ReplayResult | None]]:
        """리플레이를 한 번 열어 여러 구간을 차례로 녹화한다. 구간마다 세션이 하나씩 생긴다.

        한 구간이 실패하면(게임이 튕김 등) 리플레이를 다시 열어 그 구간만 한 번 더 해 본다."""
        people = self.lcu.participants(game_id)
        out: list[tuple[replay_plan.Clip, ReplayResult | None]] = []
        self.open_replay(game_id)
        for i, clip in enumerate(clips, 1):
            who = choose_participant(people, str(clip.follow))
            result = None
            for attempt in (1, 2):
                self.log(f"[{i}/{len(clips)}] {clip.label} · {who.champion_alias} · "
                         f"{clip.start_s:.0f}~{clip.end_s:.0f}초 (시도 {attempt})")  # fmt: skip
                try:
                    result = self._record(
                        game_id, who, None, clip.start_s, clip.end_s, close=False
                    )
                except RuntimeError as e:
                    self.log(f"실패: {e}")
                if result is not None and result.status == "completed":
                    break
                if self.close_game is not None:
                    self.close_game()
                    self.sleep(5)
                self.open_replay(game_id)
            out.append((clip, result))
        if self.close_game is not None:
            self.close_game()
        return out

    def _record(
        self,
        game_id: int,
        who: Participant,
        fog_confirmed: bool | None,
        start_s: float,
        end_s: float | None,
        *,
        close: bool,
    ) -> ReplayResult:
        """열려 있는 리플레이에서 한 구간을 녹화한다. close=True 면 끝나고 창을 닫는다."""
        warnings: list[str] = []

        # 재생 전에 멈춘 상태에서 시야·구간·카메라를 모두 맞춘 뒤 녹화와 재생을 시작한다.
        # 순서 (2026-12-24 실측): 구간 이동 직후에 게임 창이 앞으로 오면서 키를 받으면
        # 게임이 튕겼다(SentryHandleException). 그래서 창을 앞으로 가져오는 것(시야 키)은
        # 화면이 안정된 뒤·이동 전에 하고, 이동 뒤에는 창이 이미 앞일 때만 키를 보낸다.
        # Replay API 의 fogOfWar 는 '둘 다' 화면에서도 True 라 시야 확인에 못 쓴다.
        self.api.set_playback(paused=True)
        fog_ok = self.set_fog(who.team)
        self.log(f"팀 시야 키({who.team}): 보냄={fog_ok}")
        if not fog_ok:
            warnings.append(
                "팀 시야 키를 못 보냄 (게임 창이 없거나 앞으로 못 가져옴) — 시야 미확인"
            )
        self.sleep(2)
        self._seek(start_s)
        again = self.refresh_fog(who.team)  # 뒤로 이동하면 시야가 '둘 다'로 돌아가므로
        self.log(
            f"이동 뒤 시야 키 다시: {'보냄' if again else '창이 앞이 아니라 건너뜀'}"
        )
        self.sleep(1)
        target = self._camera_target(who)
        cam = False
        for _ in range(3):
            cam = self._lock_camera(who, target)
            if cam:
                break
            self.sleep(0.5)
        if not cam:
            warnings.append("카메라 고정 실패 — 자동 연출 카메라일 수 있음")
        pb = self.api.playback()
        if pb is None:
            raise RuntimeError("Replay API 응답 없음 (게임이 튕겼을 수 있음)")
        start_s = pb.time_s
        # 준비가 끝난 뒤에 세션 폴더를 만든다 (실패 시 빈 폴더가 남지 않게)
        sid = (
            f"rec_{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}_{secrets.token_hex(2)}"
        )
        sdir = self.root / "recordings" / sid
        sdir.mkdir(parents=True)
        length_s = pb.length_s if end_s is None else min(pb.length_s, float(end_s))

        started_utc = datetime.now(UTC)
        rec = self.api.start_recording(str(sdir), start_s, length_s)
        if not rec or not rec.get("recording"):
            raise RuntimeError("게임 자체 녹화를 시작하지 못함")
        self.api.set_playback(paused=False, speed=1.0)
        t0 = self.clock_ms()  # 영상 0초 ≈ 재생 시작 (남는 차이는 화면 시계로 잰다)
        self.log(f"녹화 시작: 게임 {start_s:.1f}초 ~ {length_s:.1f}초")

        status = "completed"
        with (
            (sdir / GAME_EVENTS_FILE).open("w", encoding="utf-8") as ge,
            (sdir / CLOCK_FILE).open("w", encoding="utf-8") as ck,
            (sdir / CAMERA_PATH_FILE).open("w", encoding="utf-8") as cp,
        ):
            last_clock = -10_000
            last_game_s, silent_s = start_s, 0.0
            # 첫 확인은 재생 1초 뒤 (멈춘 상태에서 붙인 고정이 재생하면서 풀린 적이 있음)
            reattached, last_cam_check, following = 0, -CAMERA_CHECK_MS, True
            cam_pos, still_since = None, 0
            while True:
                self.sleep(1)
                pb = self.api.playback()
                t = self.clock_ms() - t0
                if pb is None:
                    # 2026-12-24 실측: 녹화가 끝나면 게임이 영상 파일을 마무리하느라 11초쯤
                    # 멈춰 API 가 답을 안 한다 → 끝 근처면 정상 종료, 중간이면 잠깐 기다린다
                    if last_game_s >= length_s - NEAR_END_S:
                        break
                    silent_s += 1
                    if silent_s < SILENT_LIMIT_S:
                        continue
                    status = "incomplete"
                    warnings.append("리플레이가 녹화 도중 닫힘")
                    break
                silent_s = 0.0
                last_game_s = pb.time_s
                g = round(pb.time_s * 1000)
                ge.write(
                    json.dumps(
                        {"t_ms": max(0, t), "kind": "game_time", "game_time_ms": g}
                    )
                    + "\n"
                )
                pos = self._write_camera_pos(cp, t, g, following)
                if pos != cam_pos or not following:
                    cam_pos, still_since = pos, t
                if t - last_clock >= 10_000:
                    ck.write(json.dumps({"t_ms": max(0, t), "video_time_ms": max(0, t), "game_time_ms": g,
                                         "source": "replay_api"}) + "\n")  # fmt: skip
                    last_clock = t
                if pb.paused or pb.seeking or abs(pb.speed - 1.0) > 1e-6:
                    msg = "재생이 멈추거나 이동·배속됨 — 그 구간은 시간 맞추기에서 나뉨"
                    if msg not in warnings:
                        warnings.append(msg)
                # 따라가는 챔피언이 죽으면 자동 연출 카메라로 하이라이트를 보여 주고,
                # 부활하면 다시 그 챔피언에 붙인다 (A 요청 2026-12-24). 바뀐 때를 기록한다.
                dead = self._followed_dead(who)
                if dead is True and following:
                    following = False
                    directed = self.press("D")
                    self._camera_line(
                        ge, t, g, follow=False, reason="followed_dead", sent=directed
                    )
                elif dead is False and not following:
                    following = True
                    ok = self._lock_camera(who, target)
                    self._camera_line(
                        ge, t, g, follow=True, reason="respawned", sent=ok
                    )
                    last_cam_check = t
                if following and t - last_cam_check >= CAMERA_CHECK_MS:
                    # 카메라가 풀리면 자동 연출 카메라가 다른 캐릭터로 옮겨 다닌다 → 다시 붙인다
                    last_cam_check = t
                    if not self._camera_on(target):
                        reattached += 1
                        self._lock_camera(who, target)
                        self._camera_line(
                            ge, t, g, follow=True, reason="relock", sent=True
                        )
                if cam_pos is not None and t - still_since >= CAMERA_STILL_MS:
                    still_since = t
                    ok = self._lock_camera(who, target)
                    self._camera_line(ge, t, g, follow=True, reason="still", sent=ok)
                r = self.api.recording() or {}
                if pb.time_s >= length_s - END_MARGIN_S or not r.get("recording", True):
                    break
            self._write_events(ge, t0)
        if reattached:
            self.log(f"카메라가 {reattached}번 풀려 다시 붙임")
            warnings.append(
                f"녹화 중 카메라 고정이 {reattached}번 풀려 다시 붙임 (그 사이 1~2초는 다른 화면일 수 있음)"
            )
        end_t = self.clock_ms() - t0

        video = self._collect_video(sdir)
        if video is None:
            status = "incomplete"
            warnings.append("게임 녹화 파일(webm)을 못 찾음")
        self.api.set_playback(paused=True)
        if close and self.close_game is not None:
            # 영상 파일이 닫힌 뒤 리플레이 창을 닫는다 (경기 끝 화면 클릭 대신)
            closed = self.close_game()
            self.log(
                "리플레이 창 닫음"
                if closed
                else "리플레이 창을 못 닫음 — 직접 닫아 주세요"
            )
        # 시야 확인: 사람이 답했으면 그 답, 아니면 녹화 영상의 미니맵으로 자동 확인
        team = who.team if who.team in ("blue", "red") else None
        map_id = self.lcu.map_id(game_id)
        # 미니맵 구석 기준은 소환사의 협곡에서만 실측했다 (칼바람은 맵 모양이 달라 안 씀)
        fog = (
            self.check_fog(video)
            if video is not None and map_id == fog_check.SUMMONERS_RIFT
            else None
        )
        if fog is not None:
            self.log(
                f"시야 자동 확인: {fog.result} (일치 {fog.agree:.0%}, {fog.frames}장)"
            )
        # 미리 받은 사람 답은 키가 실제로 들어갔을 때만 믿는다
        if fog_confirmed is not None and fog_ok:
            verified, verified_by = fog_confirmed, "user"
        elif fog is not None and fog.result != "unknown" and team:
            verified, verified_by = fog.result == team, "minimap_check"
            if not verified:
                warnings.append(
                    f"미니맵 확인 결과 {fog.result} 시야 — 요청한 {team} 팀 시야가 아님"
                )
        else:
            verified, verified_by = None, None
        stats = self.measure_video(video) if video is not None else None
        mode = capture_mode_for(verified, who.team)
        session = {
            "schema_version": FORMAT_VERSION,
            "session_id": sid,
            "status": status,
            "recorder_version": RECORDER_VERSION,
            "config_hash": "replay_api_webm_30fps_1080",
            "started_at_utc": started_utc.isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"
            ),
            "ended_at_utc": datetime.now(UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "capture_mode": mode.value,
            "game": {
                "game_id": game_id,
                "player_team": who.team if who.is_me else None,
                "player_participant_id": who.participant_id if who.is_me else None,
                "map_id": map_id,
                "resolved_by": "lcu_match_history",
            },
            "replay": {
                "game_id": game_id,
                "followed_participant_id": who.participant_id,
                "followed_champion": who.champion_alias,
                "followed_is_me": who.is_me,
                "followed_team": who.team if who.team in ("blue", "red") else None,
                "fog_requested": who.team if who.team in ("blue", "red") else None,
                "fog_method": "replay_key",
                "fog_verified": verified,
                "fog_verified_by": verified_by,
                "fog_check": fog.to_dict() if fog is not None else None,
                "camera_attached": cam,
                "record_start_game_s": round(start_s, 3),
                "record_end_game_s": round(length_s, 3),
            },
            "video": {
                "relative_path": f"recordings/{sid}/{VIDEO_NAME}",
                "sha256": sha256_file(video) if video else None,
                "capture_method": "replay_api_recording",
                "encoder": "webm",
                "width": 1920,
                "height": 1080,
                "fps": 30.0,
                "capture_region_px": [0, 0, 1920, 1080],
                "video_start_t_ms": 0,
                # 실제 파일 값 (머리글 30fps 가 아님). 못 재면 벽시계 추정
                **(
                    stats.to_video_fields()
                    if stats is not None
                    else {"duration_ms": max(0, end_t)}
                ),
            },
            "inputs": {"enabled": False},
            "game_events": {
                "enabled": True,
                "relative_path": f"recordings/{sid}/{GAME_EVENTS_FILE}",
                "source": "replay_api",
                "poll_hz": 1.0,
            },
            "sync": {"relative_path": f"recordings/{sid}/{CLOCK_FILE}"},
            "warnings": warnings,
        }
        RecordingSession.from_dict(session)  # 형식 검사
        (sdir / SESSION_FILE).write_text(
            json.dumps(session, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        if video is not None:
            self._sync(sdir)
        self.log(f"끝: {sid} ({status}, {mode.value})")
        return ReplayResult(sdir, status, warnings)

    def _write_camera_pos(
        self, cp, t: int, g: int, following: bool
    ) -> tuple[int, int] | None:
        pos = (self.api.render() or {}).get("cameraPosition") or {}
        if "x" in pos and "z" in pos:  # y 는 높이. 맵 좌표의 (x, y) = 카메라의 (x, z)
            x, z = round(pos["x"]), round(pos["z"])
            line = {"t_ms": max(0, t), "game_time_ms": g, "x": x, "z": z,
                    "following": following}  # fmt: skip
            cp.write(json.dumps(line) + "\n")
            cp.flush()
            return x, z
        return None

    def _write_events(self, ge, t0: int) -> None:
        """리플레이의 공식 이벤트 (끝까지 본 뒤 한 번에). 이름은 챔피언·팀으로 바꾼다."""
        players_raw = self.api.player_list()
        players = _player_map({"allPlayers": players_raw})
        t = max(0, self.clock_ms() - t0)
        for e in self.api.event_data():
            ge.write(
                json.dumps(
                    {
                        "t_ms": t,
                        "kind": "event",
                        "event_id": int(e.get("EventID", 0)),
                        "event_name": str(e.get("EventName", "")),
                        "event_time_ms": round(float(e.get("EventTime", 0)) * 1000),
                        "payload": sanitize_event(e, players),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )

    def _collect_video(self, sdir: Path) -> Path | None:
        """게임이 '<패치>_<지역>-<경기>_NN.webm' 으로 쓴 파일 → video.webm."""
        for i in range(COLLECT_WAIT_S):  # 게임이 파일을 닫을 때까지
            files = sorted(sdir.glob("*.webm"), key=lambda p: p.stat().st_mtime)
            files = [f for f in files if f.name != VIDEO_NAME]
            rec = self.api.recording()
            # 답이 없으면 아직 마무리 중일 수 있다. 오래 없으면 게임이 닫힌 것으로 본다
            done = i >= COLLECT_WAIT_S // 2 if rec is None else not rec.get("recording")
            if files and done:
                try:
                    files[-1].replace(sdir / VIDEO_NAME)
                    return sdir / VIDEO_NAME
                except PermissionError:
                    pass  # 게임이 아직 파일을 잡고 있음
            self.sleep(1)
        return None

    def _sync(self, sdir: Path) -> None:
        from chronos.recording.timeline import apply_to_session

        try:
            r = apply_to_session(sdir, write=True, hud_clock=True)
            self.log(
                f"시간 맞추기: {r.get('status')} · 영상 보정 {r.get('video_delay_ms')}ms"
            )
        except Exception as e:  # noqa: BLE001 — 녹화는 끝났으니 경고만
            self.log(f"시간 맞추기 실패: {type(e).__name__}: {e}")


def confirm_fog(session_dir: Path, confirmed: bool) -> str:
    """녹화 뒤 사람이 화면을 보고 '그 팀 시야였다/아니었다' 를 적는다. 바뀐 capture_mode 를 돌려준다."""
    path = session_dir / SESSION_FILE
    data = json.loads(path.read_text(encoding="utf-8"))
    rp = data.get("replay") or {}
    if not rp:
        raise ValueError("리플레이 모드 세션이 아님")
    rp["fog_verified"], rp["fog_verified_by"] = confirmed, "user"
    data["replay"] = rp
    data["capture_mode"] = capture_mode_for(
        confirmed, rp.get("fog_requested") or ""
    ).value
    RecordingSession.from_dict(data)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return data["capture_mode"]


def _list(lcu: LcuClient, n: int) -> None:
    for g in lcu.recent_games(n):
        when = datetime.fromtimestamp(g.created_ms / 1000).strftime("%m-%d %H:%M")
        state = lcu.replay_state(g.game_id) or "?"
        print(
            f"{g.game_id} · {when} · {g.game_mode} · 맵 {g.map_id} · {g.duration_s // 60}분 · 리플레이 {state}"
        )
    print("참가자 보기: --game-id <번호> --people")


def _run_plan(lcu: LcuClient, a: argparse.Namespace, close: Any) -> int:
    """교전 계획대로 이어서 찍고, 교전과 세션의 연결표를 replay_plans/ 에 남긴다."""
    people = lcu.participants(a.game_id)
    me = choose_participant(people, a.follow)
    team = {p.participant_id for p in people if p.team == me.team}
    alias = {p.participant_id: p.champion_alias for p in people}
    duration_s, frames = lcu.timeline(a.game_id)
    fights = replay_plan.group_by_place(*replay_plan.read_timeline(frames))
    clips = replay_plan.plan_clips(
        fights,
        me=me.participant_id,
        team=team,
        game_end_s=duration_s - GAME_END_MARGIN_S,
        mode=a.plan,
    )
    if a.only:
        clips = [c for c in clips if c.label in a.only.split(",")]
    reasons = {f.fight_id: ", ".join(f.highlights) for f in fights}
    for c in clips:
        print(f"{c.label} · {c.start_s:.0f}~{c.end_s:.0f}초 · 카메라 {alias[c.follow]} · "
              f"본인 관여 {'O' if c.on_own_screen else 'X'} · {reasons.get(c.label, '')}")  # fmt: skip
    print(f"교전 {len(fights)}개 중 {len(clips)}구간, 합계 {sum(c.end_s - c.start_s for c in clips) / 60:.1f}분")  # fmt: skip
    if a.show_plan or not clips:
        return 0
    began = time.monotonic()
    done = ReplayRecorder(lcu, ReplayApi(), close_game=close).run_clips(
        a.game_id, clips
    )
    out = artifact_root() / "replay_plans"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"plan_{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}_{a.plan}.json"
    rows = [
        asdict(c)
        | {
            "session_id": r.session_dir.name if r else None,
            "status": r.status if r else "failed",
        }
        for c, r in done
    ]
    data = {
        "game_id": a.game_id,
        "me": me.participant_id,
        "mode": a.plan,
        "elapsed_s": round(time.monotonic() - began),
        "clips": rows,
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(x["status"] == "completed" for x in rows)
    print(f"완료 {ok}/{len(rows)}구간 · {data['elapsed_s'] / 60:.1f}분 · {path.name}")
    return 0 if ok == len(rows) else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="리플레이 모드 녹화 (끝난 경기, 한 팀 시야)"
    )
    p.add_argument("--list", action="store_true", help="최근 경기 목록")
    p.add_argument("--game-id", type=int)
    p.add_argument("--people", action="store_true", help="참가자(챔피언·팀)만 보기")
    p.add_argument(
        "--follow", default="me", help="볼 챔피언: me(기본) / 영문 이름 / 참가자 번호"
    )
    p.add_argument(
        "--fog-confirmed",
        choices=["yes", "no"],
        help="화면이 그 팀 시야였는지 사람이 확인",
    )
    p.add_argument("--start", type=float, default=0.0, help="녹화 시작 게임 시각(초)")
    p.add_argument("--end", type=float, help="녹화 끝 게임 시각(초), 기본 끝까지")
    p.add_argument(
        "--minutes", type=float, help="시작부터 이만큼(분)만 녹화 (--end 대신)"
    )
    p.add_argument(
        "--keep-open", action="store_true", help="녹화 뒤 리플레이 창을 닫지 않음"
    )
    p.add_argument(
        "--plan",
        choices=[
            replay_plan.SELF_MODE,
            replay_plan.FIGHTS_MODE,
            replay_plan.MISSED_MODE,
        ],
        help="이어 찍기: self 본인 전체 / fights 주요 교전 전부 / missed 본인이 없던 주요 교전",
    )
    p.add_argument("--show-plan", action="store_true", help="찍지 않고 계획만 보기")
    p.add_argument("--only", help="이 구간만 (예: fight_003,fight_007)")
    p.add_argument("-n", type=int, default=10)
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    lcu = LcuClient.from_lockfile()
    if a.list or not a.game_id:
        _list(lcu, a.n)
        return 0
    if a.people:
        for x in lcu.participants(a.game_id):
            print(
                f"{x.participant_id:2d} · {x.team:4s} · {x.champion_name}({x.champion_alias}){' · 나' if x.is_me else ''}"
            )
        return 0
    if a.plan:
        close = None if a.keep_open else replay_keys.close_game
        return _run_plan(lcu, a, close)
    fog = {"yes": True, "no": False}.get(a.fog_confirmed or "")
    end = a.end
    if end is None and a.minutes:
        end = a.start + a.minutes * 60
    close = None if a.keep_open else replay_keys.close_game
    r = ReplayRecorder(lcu, ReplayApi(), close_game=close).run(
        a.game_id, a.follow, fog_confirmed=fog, start_s=a.start, end_s=end
    )
    for w in r.warnings:
        print("경고:", w)
    if fog is None and sys.stdin.isatty() and (r.session_dir / SESSION_FILE).is_file():
        ans = (
            input(
                "녹화 중 화면이 고른 챔피언 팀 시야(상대 쪽 안개)였나요? [y/n/모름]: "
            )
            .strip()
            .lower()
        )
        if ans in ("y", "n"):
            print("capture_mode →", confirm_fog(r.session_dir, ans == "y"))
    return 0 if r.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

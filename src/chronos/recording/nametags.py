"""체력바 위의 닉네임을 챔피언 이름으로 바꿔 그린다 (Role A).

닉네임을 글자로 읽지 않는다. 같은 모양의 이름표끼리 묶은 뒤, 그 이름표가 화면에 보인 시각에
죽어 있던 챔피언을 하나씩 지워 누구인지 정한다. 죽은 시각은 녹화에 남은 공식 기록이다.
누구인지 정하지 못한 이름표는 흐리게 가린다. 이름표 모양은 메모리에만 두고 저장하지 않는다.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import permutations
from typing import Any

import cv2
import numpy as np

from chronos.recording.canvas import H, Letters, W, paste

Units = Sequence[Mapping[str, Any]]
Look = Callable[[np.ndarray], Units]
# 이름표 자리: 체력바 가운데에서 본 거리. 체력바 너비로 나눈 값
TAG_UP, TAG_TALL, TAG_HALF = 0.235, 0.15, 0.62
# 비교용 그림은 체력바 너비가 BAR 인 크기로 맞춘다. 찾을 때마다 너비가 1~2픽셀씩 흔들려서
# 하나하나 맞추면 가는 획이 뭉개지므로 그 경기의 가운데 값을 쓴다
BAR, SHAPE_W, SHAPE_H, SLIDE_X, SLIDE_Y = 130, 176, 28, 10, 4
SAME = 0.55  # 이보다 닮으면 같은 이름표. 다른 이름은 대개 0.35 아래다
ALIKE = 0.48  # 두 묶음의 그림끼리 닮은 정도의 가운데 값. 실제 2판에서 같은 이름은 0.53 이상, 다른 이름은 0.42 이하였다
CLEAR = 0.06  # 두 번째로 닮은 이름표보다 이만큼은 더 닮아야 확정한다
GROUP_MIN = 4  # 이보다 적게 모이면 이름표로 보지 않는다 (기절·속박 같은 글자)
EXAMPLES = 8  # 묶음마다 견줘 볼 견본 수
MIN_INK = 60
EDGE_MS = 1_200  # 죽고 살아나는 순간 앞뒤는 세지 않는다
STEP = 6  # 몇 장마다 체력바를 찾을지 (60fps 에서 0.1초)
GAP_STEPS = 4  # 이만큼 못 찾아도 같은 사람으로 이어 본다
REACH = 0.12  # 한 번 사이에 움직일 수 있는 거리 (화면 비율)
STILL = 0.03  # 이만큼 가까우면 이름이 달리 읽혀도 같은 사람이다 (한 번 잘못 읽은 것)
JUMP = 0.04  # 한 번 사이에 이보다 움직이면 그 사이 화면도 모두 읽는다
STATUS = 0.65  # 양쪽 편에 똑같이 나오면 이름이 아니라 상태 글자(정신 집중 등)다
CHAT = (0.0, 0.64, 0.25, 0.235)  # 채팅창 자리 (x, y, 너비, 높이, 화면 비율)
NEWS = (0.3, 0.085, 0.4, 0.05)  # 위쪽 가운데 처치 알림 한 줄


def tag_box(u: Mapping[str, Any]) -> tuple[int, int, int, int]:
    """이름이 적힌 네모 (x, y, 너비, 높이)."""
    size = u["width"] * W
    half, tall = size * TAG_HALF, size * TAG_TALL
    top = u["y"] * H - size * TAG_UP
    return round(u["x"] * W - half), round(top), round(2 * half), round(tall)


def shape_of(frame: np.ndarray, u: Mapping[str, Any], size: float) -> np.ndarray | None:
    """둘레보다 밝은 획만 남긴 이름표 모양. 화면 끝에 걸리거나 글자가 없으면 None.

    size: 이 경기의 체력바 너비 (픽셀)
    """
    k = size / BAR
    w, h = round(SHAPE_W * k), round(SHAPE_H * k)
    x = round(u["x"] * W - w / 2)
    y = round(u["y"] * H - size * TAG_UP - SLIDE_Y * k)
    if x < 0 or y < 0 or x + w > W or y + h > H:
        return None
    light = frame[y : y + h, x : x + w].max(axis=2).astype(np.float32)
    if abs(k - 1) > 0.02:
        light = cv2.resize(light, (SHAPE_W, SHAPE_H), interpolation=cv2.INTER_AREA)
    else:
        light = cv2.resize(light, (SHAPE_W, SHAPE_H), interpolation=cv2.INTER_NEAREST)
    shape = np.clip((light - cv2.blur(light, (9, 9))) / 60, -0.5, 1)
    return shape if (shape > 0.7).sum() >= MIN_INK else None


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """조금 밀려 있어도 닮은 정도 (-1~1)."""
    core = b[SLIDE_Y:-SLIDE_Y, SLIDE_X:-SLIDE_X]
    return float(cv2.matchTemplate(a, core, cv2.TM_CCOEFF_NORMED).max())


@dataclass
class Sample:
    side: str
    shape: np.ndarray
    at_ms: int
    me: bool = False


@dataclass
class Tag:
    side: str
    # 견본. 평균은 가는 획을 뭉개 다른 이름과 섞이므로 내지 않는다
    shapes: list[np.ndarray]
    seen: list[int] = field(default_factory=list)  # 보인 시각 (영상 ms)
    me: int = 0
    name: str | None = None


def group(samples: Sequence[Sample]) -> list[Tag]:
    """닮은 것이 가장 많은 그림부터 그 둘레를 한 묶음으로 떼어 낸다."""
    tags = []
    for side in sorted({s.side for s in samples}):
        rest = [s for s in samples if s.side == side]
        near = np.eye(len(rest), dtype=np.float32)
        for i, a in enumerate(rest):
            for j in range(i):
                near[i, j] = near[j, i] = likeness(a.shape, rest[j].shape)
        left = np.ones(len(rest), bool)
        middles: list[int] = []
        while left.any():
            count = ((near >= SAME) & left).sum(axis=1) * left
            middle = int(count.argmax())
            if count[middle] < GROUP_MIN:
                break
            middles.append(middle)
            left[near[middle] >= SAME] = False
        if not middles:
            continue
        # 닮은 이름끼리 섞이지 않게, 모두 가장 닮은 가운데 그림 쪽으로 다시 나눈다
        for _ in range(5):
            owner = np.where(near[middles].max(axis=0) >= SAME, near[middles].argmax(axis=0), -1)  # fmt: skip
            parts = [np.flatnonzero(owner == g) for g in range(len(middles))]
            parts = [p for p in parts if len(p) >= GROUP_MIN]
            again = [int(p[near[np.ix_(p, p)].sum(axis=1).argmax()]) for p in parts]
            if again == middles or not again:
                break
            middles = again
        # 배경 때문에 갈라진 같은 이름을 합친다
        parts.sort(key=len, reverse=True)
        whole: list[np.ndarray] = []
        for part in parts:
            for g, big in enumerate(whole):
                if np.median(near[np.ix_(big, part)]) >= ALIKE:
                    whole[g] = np.concatenate([big, part])
                    break
            else:
                whole.append(part)
        for members in whole:
            middle = members[near[np.ix_(members, members)].sum(axis=1).argmax()]
            # 아주 닮은 것부터 겨우 닮은 것까지 고르게 견본으로 남긴다
            ranked = members[np.argsort(-near[middle][members])]
            chosen = ranked[np.unique(np.linspace(0, len(ranked) - 1, EXAMPLES).astype(int))]  # fmt: skip
            tags.append(
                Tag(side, [rest[i].shape for i in chosen],
                    [rest[i].at_ms for i in members], sum(rest[i].me for i in members))
            )  # fmt: skip
    return tags


def dead_spans(
    kills: Iterable[tuple[int, str]], states: Iterable[tuple[int, Mapping[str, float]]]
) -> dict[str, list[tuple[int, int]]]:
    """(처치 시각, 쓰러진 챔피언)과 (시각, {죽어 있는 챔피언: 남은 초}) → 죽어 있던 구간.

    남은 시간을 아직 모르면 처치 직후 3초만 죽어 있던 것으로 본다.
    """
    rows = sorted(states, key=lambda r: r[0])
    times = [t for t, _ in rows]
    out: dict[str, list[tuple[int, int]]] = {}
    for at, who in kills:
        end = at + 3000
        i = bisect_right(times, at)
        if i < len(rows) and who in rows[i][1]:
            end = max(end, round(rows[i][0] + rows[i][1][who] * 1000))
        out.setdefault(who, []).append((at, end))
    return out


def name_tags(
    tags: Sequence[Tag],
    teams: Mapping[str, Sequence[str]],
    dead: Mapping[str, Sequence[tuple[int, int]]],
    me: str,
) -> None:
    """묶음마다 챔피언을 정해 name 에 적는다. 확실하지 않으면 비워 둔다.

    teams: {"us": 우리 팀 챔피언들, "them": 상대 챔피언들}
    """

    def clashes(tag: Tag, who: str) -> int:
        """죽어 있는데 보인 횟수. 틀린 짝이면 커진다."""
        return sum(any(a + EDGE_MS < t < b - EDGE_MS for a, b in dead.get(who, ())) for t in tag.seen)  # fmt: skip

    def status(tag: Tag) -> bool:
        """누구에게나 뜨는 상태 글자인지. 내 체력바에도 떴거나 상대편에도 같은 글자가 있다."""
        return tag.me * 5 > len(tag.seen) or any(
            o.side != tag.side and likeness(o.shapes[0], tag.shapes[0]) >= STATUS
            for o in tags if o.shapes and tag.shapes
        )  # fmt: skip

    for side, champions in teams.items():
        found = sorted((t for t in tags if t.side == side), key=lambda t: -len(t.seen))
        rest = list(champions)
        mine = max(found, key=lambda t: t.me, default=None)
        if side == "us" and mine is not None and mine.me and me in rest:
            mine.name = me
            rest.remove(me)
        found = [t for t in found if t.name is None and len(t.seen) >= GROUP_MIN and not status(t)]  # fmt: skip
        found = found[: len(rest)]
        if not found:
            continue
        table = [[clashes(t, c) for c in rest] for t in found]
        plans = sorted(
            (sum(table[i][j] for i, j in enumerate(p)), p)
            for p in permutations(range(len(rest)), len(found))
        )
        best, chosen = plans[0]
        for i, tag in enumerate(found):
            # 이 이름표만 다른 챔피언으로 바꾼 다음 안보다 뚜렷이 나아야 확정한다
            other = next((c for c, p in plans if p[i] != chosen[i]), None)
            if other is None or other - best >= 2:
                tag.name = rest[chosen[i]]


@dataclass
class Track:
    """한 사람의 체력바가 이어진 자국. 이름은 내내 본 것을 모아 한 번만 정한다."""

    side: str
    spots: list[tuple[int, Mapping[str, Any]]] = field(default_factory=list)
    votes: dict[str, float] = field(default_factory=dict)
    name: str | None = None

    def add(self, n: int, u: Mapping[str, Any], name: str | None, score: float) -> None:
        self.spots.append((n, u))
        if name:
            self.votes[name] = self.votes.get(name, 0.0) + score

    @property
    def likely(self) -> str | None:
        return max(self.votes, key=self.votes.__getitem__, default=None)  # type: ignore[arg-type]

    def at(self, n: int) -> dict[str, Any] | None:
        """n 번째 화면에서의 자리. 나타나기 직전과 사라진 직후에도 가리도록 조금 넓게 본다."""
        first, last = self.spots[0][0], self.spots[-1][0]
        if not first - STEP < n < last + STEP:
            return None
        i = bisect_right(self.spots, n, key=lambda s: s[0])
        (p, a), (q, b) = self.spots[max(0, i - 1)], self.spots[min(i, len(self.spots) - 1)]  # fmt: skip
        k = (n - p) / (q - p) if q > p else 0.0
        where = {c: a[c] + (b[c] - a[c]) * k for c in ("x", "y")}
        return {**a, **where, "name": self.name}


class NameTags:
    def __init__(self, look: Look, letters: Letters, me: str | None = None) -> None:
        self.look, self.letters, self.me = look, letters, me
        self.tags: list[Tag] = []
        self.size = float(BAR)

    def find(self, shape: np.ndarray, side: str) -> tuple[Tag | None, float]:
        near = [(max(likeness(s, shape) for s in t.shapes), t) for t in self.tags if t.side == side]  # fmt: skip
        near.sort(key=lambda r: -r[0])
        if not near or near[0][0] < SAME:
            return None, 0.0
        score, tag = near[0]
        unclear = len(near) > 1 and score - near[1][0] < CLEAR
        return (None, 0.0) if unclear else (tag, score)

    def learn(self, frames: Iterable[tuple[int, np.ndarray]]) -> None:
        """경기 여러 곳의 화면에서 이름표를 모아 묶는다."""
        widths: list[float] = []
        samples = []
        for at_ms, frame in frames:
            units = self.look(frame)
            widths += [u["width"] * W for u in units]
            if widths:
                self.size = float(np.median(widths))
            for u in units:
                shape = shape_of(frame, u, self.size)
                if shape is not None:
                    samples.append(Sample(u["side"], shape, at_ms, bool(u["me"])))
        self.tags = group(samples)

    def read(self, frames: Iterable[np.ndarray]) -> list[Track]:
        """토막 하나를 먼저 훑어 누가 어디로 움직이는지 모두 알아낸다."""
        tracks: list[Track] = []
        between: list[tuple[int, np.ndarray]] = []
        before: Units = ()
        for n, frame in enumerate(frames):
            if n % STEP:
                between.append((n, frame))
                continue
            now = self.look(frame)
            if n and self._jumped(before, now):
                # 화면이 확 움직였다. 사이를 짐작하지 않고 한 장씩 읽는다
                for m, f in between:
                    self._extend(tracks, m, self._named(f, self.look(f)))
            self._extend(tracks, n, self._named(frame, now))
            before = now
            between.clear()
        # 같은 챔피언이 한 화면에 둘일 수는 없다. 근거가 약한 쪽은 이름을 비운다
        for t in sorted(tracks, key=lambda t: -max(t.votes.values(), default=0.0)):
            clash = any(
                o.name == t.likely and o.side == t.side
                and o.spots[0][0] <= t.spots[-1][0] and t.spots[0][0] <= o.spots[-1][0]
                for o in tracks if o is not t
            )  # fmt: skip
            t.name = None if clash else t.likely
        return tracks

    def _named(self, frame: np.ndarray, units: Units) -> list[tuple[Any, str | None, float]]:  # fmt: skip
        out = []
        for u in units:
            name, score = (self.me, 1.0) if u["me"] else (None, 0.0)
            shape = None if name else shape_of(frame, u, self.size)
            if shape is not None:
                tag, score = self.find(shape, u["side"])
                name = tag.name if tag else None
            out.append((u, name, score))
        return out

    @staticmethod
    def _jumped(before: Units, now: Units) -> bool:
        for a, b in ((before, now), (now, before)):
            for u in a:
                near = (abs(u["x"] - v["x"]) + abs(u["y"] - v["y"]) for v in b if v["side"] == u["side"])  # fmt: skip
                if min(near, default=1.0) > JUMP:
                    return True
        return False

    @staticmethod
    def _extend(tracks: list[Track], n: int, seen: Sequence[tuple[Any, str | None, float]]) -> None:  # fmt: skip
        pairs = []
        for t in tracks:
            m, a = t.spots[-1]
            steps = max(1.0, (n - m) / STEP)
            if steps > GAP_STEPS:
                continue
            for i, (u, name, _) in enumerate(seen):
                if u["side"] != t.side:
                    continue
                far = abs(a["x"] - u["x"]) + abs(a["y"] - u["y"])
                other = bool(name and t.likely and name != t.likely)
                # 이름이 다르면 대개 스쳐 지나간 다른 사람이다
                if far < (STILL if other else REACH * steps):
                    pairs.append((far + STILL * other, i, t))
        used: set[int] = set()
        grown: set[int] = set()
        for _, i, t in sorted(pairs, key=lambda p: p[0]):
            if i not in used and id(t) not in grown:
                used.add(i)
                grown.add(id(t))
                t.add(n, *seen[i])
        for i, row in enumerate(seen):
            if i not in used:
                tracks.append(Track(row[0]["side"]))
                tracks[-1].add(n, *row)

    def cover(self, frame: np.ndarray, units: Iterable[Mapping[str, Any]]) -> None:
        """닉네임 글자를 지우고 챔피언 이름을 적는다. 모르면 지우기만 한다."""
        boxes = [(tag_box(u), u.get("name")) for u in units]
        for (x, y, w, h), _ in boxes:
            erase_text(frame, x - 8, y - 3, w + 16, h + 6)
        for (x, y, w, h), name in boxes:
            if name:
                label = self.letters.make(name, max(12, round(h * 0.86)), edge=1)
                paste(frame, label, x + w / 2, y + h / 2, center=True)


def erase_text(frame: np.ndarray, x: int, y: int, w: int, h: int) -> None:
    """네모 안의 밝은 글자와 그 테두리만 둘레 색으로 메운다. 배경은 건드리지 않는다."""
    a, b = max(0, x), max(0, y)
    roi = frame[b : min(H, y + h), a : min(W, x + w)]
    if min(roi.shape[:2]) < 4:
        return
    light = cv2.morphologyEx(roi.max(axis=2), cv2.MORPH_TOPHAT, np.ones((7, 7), np.uint8))  # fmt: skip
    ink = cv2.dilate((light > 32).astype(np.uint8), np.ones((5, 5), np.uint8))
    if not ink.any():
        return
    keep = (1 - ink).astype(np.float32)
    # 글자가 아닌 점들만으로 낸 둘레 평균
    fill = cv2.GaussianBlur(roi.astype(np.float32) * keep[..., None], (0, 0), 7)
    weight = cv2.GaussianBlur(keep, (0, 0), 7)[..., None]
    fill = (fill + roi.mean(axis=(0, 1)) * 0.02) / (weight + 0.02)
    k = np.maximum(ink, cv2.GaussianBlur(ink.astype(np.float32), (0, 0), 1.2))[..., None]  # fmt: skip
    roi[:] = (roi * (1 - k) + fill * k).astype(np.uint8)


def cover_chat(frame: np.ndarray) -> None:
    """채팅과 처치 알림에는 닉네임이 그대로 나오므로 글자를 지운다."""
    for x, y, w, h in (CHAT, NEWS):
        erase_text(frame, round(x * W), round(y * H), round(w * W), round(h * H))

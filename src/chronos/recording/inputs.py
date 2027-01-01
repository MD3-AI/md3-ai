"""마우스·게임 키 입력 기록 (폴링 방식, CAPTURE_OPTIONS.md I1).

원칙 (12-22 합의):
- 게임 창이 맨 앞일 때만 기록한다.
- 허용 목록에 있는 키만 **읽는다**. 다른 키는 상태를 묻지도 않는다 → 채팅 글자가 남지 않는다.
- 게임에 아무것도 보내지 않는다. 운영체제에 "지금 커서 위치·키 상태"만 묻는다.

구조: `InputSource`(운영체제에 묻는 부분)와 `InputPoller`(바뀐 것만 기록)를 나눴다.
테스트는 가짜 InputSource 로 하고, 실제 Windows 구현은 `WindowsInputSource`.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

# 키 이름 → Windows 가상 키 코드
_VK_SPECIAL = {"TAB": 0x09, "SPACE": 0x20, "ESC": 0x1B}
MOUSE_BUTTON_VK = {"left": 0x01, "right": 0x02, "middle": 0x04}

# 롤 게임 창 제목 (변경되면 설정으로 바꾼다)
LOL_WINDOW_TITLE = "League of Legends (TM) Client"


def key_to_vk(key: str) -> int:
    if key in _VK_SPECIAL:
        return _VK_SPECIAL[key]
    if len(key) == 1 and (key.isdigit() or "A" <= key <= "Z"):
        return ord(key)
    raise ValueError(f"unsupported key name: {key}")


@dataclass(frozen=True)
class InputSnapshot:
    """한 번 물어본 결과. x, y 는 모니터 픽셀 좌표."""

    foreground: bool
    x: int = 0
    y: int = 0
    buttons: frozenset[str] = frozenset()
    keys: frozenset[str] = frozenset()


class InputSource(Protocol):
    def read(self) -> InputSnapshot: ...


@dataclass
class InputPoller:
    """주기적으로 InputSource 를 읽어 바뀐 것만 사건으로 만든다.

    좌표는 녹화 영역 기준으로 바꾼다 (영상 픽셀과 같은 좌표).
    녹화 영역 밖 마우스 이동은 기록하지 않는다.
    """

    source: InputSource
    clock_ms: Callable[[], int]
    emit: Callable[[dict[str, Any]], None]
    region: tuple[int, int, int, int]  # x, y, 너비, 높이
    on_focus_change: Callable[[int, bool], None] | None = None
    # 이중 안전장치: 입력 부품이 실수로 다른 키를 줘도 여기서 버린다
    keys_allowlist: frozenset[str] | None = None
    _foreground: bool | None = None
    _pos: tuple[int, int] | None = None
    _buttons: frozenset[str] = frozenset()
    _keys: frozenset[str] = frozenset()

    def _local(self, x: int, y: int) -> tuple[int, int] | None:
        rx, ry, w, h = self.region
        lx, ly = x - rx, y - ry
        if 0 <= lx < w and 0 <= ly < h:
            return lx, ly
        return None

    def poll_once(self) -> None:
        snap = self.source.read()
        if self.keys_allowlist is not None:
            snap = InputSnapshot(
                snap.foreground,
                snap.x,
                snap.y,
                snap.buttons,
                snap.keys & self.keys_allowlist,
            )
        t = self.clock_ms()

        # 창 전환: 앞/뒤가 바뀔 때 한 줄 남기고, 뒤에 있는 동안은 아무것도 기록 안 함
        if snap.foreground != self._foreground:
            if self._foreground is not None:
                self.emit({"t_ms": t, "type": "focus", "foreground": snap.foreground})
            if self.on_focus_change:
                self.on_focus_change(t, snap.foreground)
            self._foreground = snap.foreground
            # 상태 초기화: 돌아왔을 때 이미 눌린 키는 새로 눌린 것으로 보지 않는다
            self._buttons, self._keys, self._pos = snap.buttons, snap.keys, None
            if not snap.foreground:
                return
        if not snap.foreground:
            return

        local = self._local(snap.x, snap.y)
        if local is not None and local != self._pos:
            self.emit({"t_ms": t, "type": "mouse_move", "x": local[0], "y": local[1]})
            self._pos = local

        for b in sorted(snap.buttons ^ self._buttons):
            if local is None:
                continue  # 영역 밖 클릭은 좌표가 없어 기록하지 않음
            kind = "mouse_down" if b in snap.buttons else "mouse_up"
            self.emit(
                {"t_ms": t, "type": kind, "button": b, "x": local[0], "y": local[1]}
            )
        for k in sorted(snap.keys ^ self._keys):
            kind = "key_down" if k in snap.keys else "key_up"
            self.emit({"t_ms": t, "type": kind, "key": k})
        self._buttons, self._keys = snap.buttons, snap.keys


def game_region(title: str = LOL_WINDOW_TITLE) -> tuple[int, int, int, int] | None:
    """게임 화면이 모니터에서 차지하는 실제 픽셀 [x, y, 너비, 높이]. 모르면 None.

    설정의 해상도만 믿으면 그보다 큰 화면에서 오른쪽·아래쪽 마우스가 기록되지 않는다.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()
    user32.FindWindowW.restype = wintypes.HWND
    hwnd = user32.FindWindowW(None, title)
    if not hwnd or user32.IsIconic(wintypes.HWND(hwnd)):
        return None
    rect, corner = wintypes.RECT(), wintypes.POINT(0, 0)
    user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(corner))
    if rect.right < 640 or rect.bottom < 360 or corner.x < 0 or corner.y < 0:
        return None
    return corner.x, corner.y, rect.right, rect.bottom


@dataclass
class WindowsInputSource:
    """Windows API(ctypes)로 커서 위치·버튼·허용 키 상태를 묻는다. Windows 전용.

    - DPI 인식을 켜야 커서 좌표가 실제 모니터 픽셀과 맞는다 (안 켜면 배율만큼 어긋남).
    - 게임 창 판별은 맨 앞 창 제목으로 한다 (프로토타입. 프로세스 이름 확인은 후속).
    """

    keys_allowlist: Iterable[str]
    window_title: str = LOL_WINDOW_TITLE
    _vks: dict[str, int] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("WindowsInputSource works only on Windows")
        import ctypes

        self._user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        try:  # 모니터별 DPI 인식 (Windows 8.1+)
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            self._user32.SetProcessDPIAware()
        self._vks = {k: key_to_vk(k) for k in self.keys_allowlist}
        self._point = ctypes.wintypes.POINT()  # type: ignore[attr-defined]
        self._title = ctypes.create_unicode_buffer(256)
        self._ctypes = ctypes

    def _pressed(self, vk: int) -> bool:
        return bool(self._user32.GetAsyncKeyState(vk) & 0x8000)

    def read(self) -> InputSnapshot:
        hwnd = self._user32.GetForegroundWindow()
        self._user32.GetWindowTextW(hwnd, self._title, 256)
        if self._title.value != self.window_title:
            return InputSnapshot(foreground=False)
        self._user32.GetCursorPos(self._ctypes.byref(self._point))
        return InputSnapshot(
            foreground=True,
            x=self._point.x,
            y=self._point.y,
            buttons=frozenset(
                b for b, vk in MOUSE_BUTTON_VK.items() if self._pressed(vk)
            ),
            keys=frozenset(k for k, vk in self._vks.items() if self._pressed(vk)),
        )

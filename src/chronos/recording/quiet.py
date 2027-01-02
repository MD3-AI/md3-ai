"""사용자가 다른 게임을 하고 있으면 영상 만들기를 멈춘다 (Role A)."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable


def full_screen() -> bool:
    """전체 화면 프로그램이 떠 있는지 Windows 에 묻는다. 어떤 프로그램인지는 보지 않는다."""
    if sys.platform != "win32":
        return False
    import ctypes

    state = ctypes.c_int()
    if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)):  # type: ignore[attr-defined]
        return False
    return state.value in (2, 3)  # 전체 화면 프로그램, 전체 화면 게임


class Patience:
    """이따금 부르면, 바쁜 동안 기다렸다가 돌아온다. 확인은 몇 초에 한 번만 한다."""

    def __init__(
        self,
        busy: Callable[[], bool],
        *,
        say: Callable[[str], None] = lambda _m: None,
        every_s: float = 3.0,
        nap_s: float = 2.0,
    ) -> None:
        self.busy, self.say, self.every_s, self.nap_s = busy, say, every_s, nap_s
        self._last = float("-inf")

    def __call__(self) -> None:
        if time.monotonic() - self._last < self.every_s:
            return
        told = False
        while self.busy():
            if not told:
                self.say("게임이 끝나기를 기다리는 중")
                told = True
            time.sleep(self.nap_s)
        self._last = time.monotonic()

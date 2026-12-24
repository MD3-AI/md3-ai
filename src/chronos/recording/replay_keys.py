"""리플레이 창 키 입력 — 팀 시야 고르기 (Role A, Windows 전용).

공식 Replay API 로는 어느 팀 시야인지 못 고른다 (FUTURE_PLAN 10장). 그래서 리플레이 창에만
기본 단축키를 보낸다: F1 블루 시야 · F2 레드 시야 · F3 둘 다 (2026-12-24 실제 리플레이에서 확인).
- **리플레이(끝난 경기) 창에만** 쓴다. 실제 게임 중에는 쓰지 않는다 (`supervisor` 가 리플레이 상태일 때만 호출).
- 키를 누르면 카메라가 옮겨지므로 누른 뒤 `ReplayApi.attach_camera` 로 다시 고정한다.
- 합의 필요(B): 키 입력 자동화를 앱 기능으로 쓰는 것.
"""

from __future__ import annotations

import sys
import time

FOG_KEY = {"blue": "F1", "red": "F2", "both": "F3"}
SCAN_CODE = {
    "F1": 0x3B, "F2": 0x3C, "F3": 0x3D,
    "S": 0x1F, "D": 0x20,  # 수동 카메라 / 자동 연출 카메라
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,  # 블루 선수 1~5
    "Q": 0x10, "W": 0x11, "E": 0x12, "R": 0x13, "T": 0x14,  # 레드 선수 1~5
}  # fmt: skip
# 관전 단축키 (LoL 위키 Spectator Mode): 수동 카메라(S)에서 선수 키를 두 번 누르면 계속 따라간다.
PLAYER_KEYS = {"blue": ["1", "2", "3", "4", "5"], "red": ["Q", "W", "E", "R", "T"]}
GAME_PROCESS = "League of Legends.exe"


def _find_game_window() -> int | None:
    """게임 프로세스의 보이는 창 핸들."""
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(
            0x1000, False, pid.value
        )  # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            buf = ctypes.create_unicode_buffer(260)
            size = wintypes.DWORD(260)
            ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
            if ok and buf.value.lower().endswith(GAME_PROCESS.lower()):
                found.append(hwnd)
            kernel32.CloseHandle(h)
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else None


def press(key: str, *, steal_focus: bool = True) -> bool:
    """게임 창을 앞으로 가져와 key 를 한 번 누른다. 창이 없거나 Windows 가 아니면 False.

    steal_focus=False 면 게임 창이 이미 맨 앞일 때만 보낸다 (구간 이동 직후에 창을
    앞으로 가져오면 게임이 튕겼기 때문)."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]  # fmt: skip

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    hwnd = _find_game_window()
    if hwnd is None:
        return False
    user32 = ctypes.windll.user32
    if not steal_focus and user32.GetForegroundWindow() != hwnd:
        return False
    if not _bring_to_front(hwnd):
        # 2026-12-24: 확인 없이 보내면 키가 다른 창(편집기 등)으로 갈 수 있다 → 보내지 않는다
        return False
    scan = SCAN_CODE[key]
    for flags in (0x0008, 0x0008 | 0x0002):  # SCANCODE, SCANCODE|KEYUP
        inp = INPUT(type=1)
        inp.ki = KEYBDINPUT(0, scan, flags, 0, 0)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.06)
    return True


def _bring_to_front(hwnd: int, tries: int = 5) -> bool:
    """게임 창을 맨 앞으로. Windows 는 뒤에 있는 프로그램의 창 전환을 막을 때가 있어
    Alt 를 한 번 눌렀다 떼서 허용받는다(일반적인 방법). 실제로 앞에 왔는지 확인한다."""
    import ctypes

    user32 = ctypes.windll.user32
    for _ in range(tries):
        if user32.GetForegroundWindow() == hwnd:
            return True
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE (최소화돼 있으면 되살림)
        user32.keybd_event(0x12, 0, 0, 0)  # Alt 누름
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, 0x0002, 0)  # Alt 뗌
        time.sleep(0.4)
    return user32.GetForegroundWindow() == hwnd


def close_game(timeout_s: float = 15.0) -> bool:
    """녹화가 끝난 리플레이 창을 닫는다 (경기 끝 화면 클릭 대신).
    창에 닫기 요청(WM_CLOSE)을 보내고, 안 닫히면 게임 프로세스를 끝낸다.
    우리 앱이 LCU 로 띄운 리플레이에만 쓴다."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = _find_game_window()
    if hwnd is None:
        return True
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    waited = 0.0
    while waited < timeout_s:
        time.sleep(0.5)
        waited += 0.5
        if _find_game_window() is None:
            return True
    h = kernel32.OpenProcess(0x0001, False, pid.value)  # PROCESS_TERMINATE
    if not h:
        return False
    ok = bool(kernel32.TerminateProcess(h, 0))
    kernel32.CloseHandle(h)
    return ok


def set_fog(team: str, *, steal_focus: bool = True) -> bool:
    return press(FOG_KEY[team], steal_focus=steal_focus)


def refresh_fog(team: str) -> bool:
    """구간 이동 뒤 시야 키를 한 번 더 (창이 이미 앞일 때만).
    뒤로 이동하면 리플레이가 처음부터 다시 돌며 시야가 '둘 다'로 돌아간다(2026-12-24 실측)."""
    return set_fog(team, steal_focus=False)

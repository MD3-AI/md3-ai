"""게임 프로세스에서 나는 소리만 녹음한다 (Windows 10 2004 이상, Role A).

Windows 의 프로세스 루프백(WASAPI)을 ctypes 로 직접 쓴다. 고른 프로세스와 그 자식의 소리만 들어오므로
디스코드 통화, 음악, 알림, 마이크는 담기지 않는다. 게임 메모리를 읽거나 게임에 끼어들지 않는다.

소리가 없는 동안에는 데이터가 오지 않으므로, 데이터마다 붙은 시각을 보고 빈 곳을 무음으로 채운다.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import threading
import time
import wave
from collections.abc import Callable
from ctypes import POINTER, byref, c_void_p
from pathlib import Path

RATE, CHANNELS, WIDTH = 48_000, 2, 2
FRAME = CHANNELS * WIDTH
GAME_EXE = "League of Legends.exe"
GAP_FRAMES = (
    RATE // 50
)  # 20ms 넘게 비면 무음으로 채운다. 그보다 작으면 시각 오차로 본다


def find_game_pid(name: str = GAME_EXE) -> int | None:
    if sys.platform != "win32":
        return None
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {name}", "/NH", "/FO", "CSV"],
        capture_output=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.decode("ascii", "replace")
    for line in out.splitlines():
        cells = line.strip().strip('"').split('","')
        if len(cells) > 1 and cells[0].lower() == name.lower():
            return int(cells[1])
    return None


class GUID(ctypes.Structure):
    _fields_ = [
        ("a", ctypes.c_uint32),
        ("b", ctypes.c_uint16),
        ("c", ctypes.c_uint16),
        ("d", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def of(cls, text: str) -> GUID:
        import uuid

        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


IID_UNKNOWN = "00000000-0000-0000-C000-000000000046"
IID_AGILE = "94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90"
IID_HANDLER = "41D949AB-9862-444A-80F6-C261334DA5EB"
IID_CLIENT = "1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"
IID_CAPTURE = "C8ADBD64-E71E-48a0-A4DE-185C395CD317"


class _Format(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("tag", ctypes.c_uint16),
        ("channels", ctypes.c_uint16),
        ("rate", ctypes.c_uint32),
        ("bytes_per_s", ctypes.c_uint32),
        ("align", ctypes.c_uint16),
        ("bits", ctypes.c_uint16),
        ("extra", ctypes.c_uint16),
    ]


class _Activation(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),  # 1 = 프로세스 루프백
        ("pid", ctypes.c_uint32),
        ("mode", ctypes.c_int),  # 0 = 이 프로세스와 자식만
    ]


class _Blob(ctypes.Structure):
    """PROPVARIANT (VT_BLOB)."""

    _fields_ = [
        ("vt", ctypes.c_uint16),
        ("r1", ctypes.c_uint16),
        ("r2", ctypes.c_uint16),
        ("r3", ctypes.c_uint16),
        ("size", ctypes.c_uint32),
        ("data", c_void_p),
    ]


def _check(hr: int, what: str) -> None:
    if hr < 0:
        raise OSError(f"{what} 실패 (0x{hr & 0xFFFFFFFF:08X})")


def _method(obj: c_void_p, index: int, *types):
    """COM 객체의 index 번째 함수."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    call = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *types)(table[index])
    return lambda *args: call(obj, *args)


class _Handler:
    """ActivateAudioInterfaceAsync 가 끝나면 불리는 COM 객체."""

    def __init__(self) -> None:
        self.done = threading.Event()
        known = [GUID.of(i) for i in (IID_UNKNOWN, IID_AGILE, IID_HANDLER)]
        known = [bytes(k) for k in known]

        def query(this, iid, out):
            if bytes(iid.contents) in known:
                out[0] = this
                return 0
            out[0] = None
            return -2147467262  # E_NOINTERFACE

        def completed(_this, _operation):
            self.done.set()
            return 0

        fn = ctypes.WINFUNCTYPE
        self._calls = (
            fn(ctypes.c_long, c_void_p, POINTER(GUID), POINTER(c_void_p))(query),
            fn(ctypes.c_ulong, c_void_p)(lambda _t: 2),
            fn(ctypes.c_ulong, c_void_p)(lambda _t: 1),
            fn(ctypes.c_long, c_void_p, c_void_p)(completed),
        )
        self._table = (c_void_p * 4)(
            *(ctypes.cast(c, c_void_p).value for c in self._calls)
        )
        self._object = (c_void_p * 1)(ctypes.addressof(self._table))
        self.pointer = c_void_p(ctypes.addressof(self._object))


class _Loopback:
    """한 프로세스의 소리를 받는 WASAPI 연결. 만든 스레드에서만 쓴다."""

    def __init__(self, pid: int) -> None:
        ctypes.WinDLL("ole32").CoInitializeEx(None, 0)
        activate = ctypes.WinDLL("mmdevapi").ActivateAudioInterfaceAsync
        activate.argtypes = [
            ctypes.c_wchar_p,
            POINTER(GUID),
            POINTER(_Blob),
            c_void_p,
            POINTER(c_void_p),
        ]
        activate.restype = ctypes.c_long
        params = _Activation(1, pid, 0)
        blob = _Blob(65, 0, 0, 0, ctypes.sizeof(params), ctypes.addressof(params))
        handler, operation = _Handler(), c_void_p()
        _check(
            activate(
                "VAD\\Process_Loopback",
                byref(GUID.of(IID_CLIENT)),
                byref(blob),
                handler.pointer,
                byref(operation),
            ),
            "게임 소리 연결",
        )
        if not handler.done.wait(5):
            raise OSError("게임 소리 연결이 5초 안에 끝나지 않음")
        self._keep = (handler, params, blob)
        result, client = ctypes.c_long(), c_void_p()
        _check(
            _method(operation, 3, POINTER(ctypes.c_long), POINTER(c_void_p))(
                byref(result), byref(client)
            ),
            "게임 소리 연결 결과",
        )
        _check(result.value, "게임 소리 연결 결과")
        self.client = client
        fmt = _Format(1, CHANNELS, RATE, RATE * FRAME, FRAME, WIDTH * 8, 0)
        # 공유 방식, 루프백 + 형식 자동 변환, 버퍼 0.2초
        flags = 0x00020000 | 0x80000000 | 0x08000000
        long, i64 = ctypes.c_long, ctypes.c_int64
        _check(
            _method(
                client, 3, long, ctypes.c_uint32, i64, i64, POINTER(_Format), c_void_p
            )(0, flags, 2_000_000, 0, byref(fmt), None),
            "게임 소리 설정",
        )
        self.capture = c_void_p()
        _check(
            _method(client, 14, POINTER(GUID), POINTER(c_void_p))(
                byref(GUID.of(IID_CAPTURE)), byref(self.capture)
            ),
            "게임 소리 읽기 준비",
        )
        u32, u64 = ctypes.c_uint32, ctypes.c_uint64
        self._get = _method(
            self.capture, 3, POINTER(c_void_p), POINTER(u32), POINTER(u32),
            POINTER(u64), POINTER(u64),
        )  # fmt: skip
        self._release = _method(self.capture, 4, u32)
        self._next = _method(self.capture, 5, POINTER(u32))
        _check(_method(client, 10)(), "게임 소리 시작")

    def read(self) -> list[tuple[int, bytes]]:
        """지금까지 들어온 (시각 ns, 소리). 시각은 perf_counter 와 같은 시계."""
        out = []
        size = ctypes.c_uint32()
        while self._next(byref(size)) >= 0 and size.value:
            data, n, flags = c_void_p(), ctypes.c_uint32(), ctypes.c_uint32()
            at, qpc = ctypes.c_uint64(), ctypes.c_uint64()
            hr = self._get(byref(data), byref(n), byref(flags), byref(at), byref(qpc))
            _check(hr, "게임 소리 읽기")
            silent = flags.value & 2
            raw = bytes(n.value * FRAME) if silent else ctypes.string_at(data, n.value * FRAME)  # fmt: skip
            self._release(n.value)
            out.append((qpc.value * 100, raw))
        return out

    def close(self) -> None:
        _method(self.client, 11)()
        for obj in (self.capture, self.client):
            _method(obj, 2)()


class AudioTrack:
    """들어온 시각에 맞춰 WAV 에 적는다. 파일의 0초는 `start_ns` 다."""

    def __init__(self, path: Path, start_ns: int) -> None:
        self.start_ns, self.frames = start_ns, 0
        self._wav = wave.open(str(path), "wb")  # noqa: SIM115 - close() 에서 닫는다
        self._wav.setnchannels(CHANNELS)
        self._wav.setsampwidth(WIDTH)
        self._wav.setframerate(RATE)

    def add(self, at_ns: int, raw: bytes) -> None:
        want = round((at_ns - self.start_ns) * RATE / 1e9)
        gap = want - self.frames
        if gap > GAP_FRAMES:
            self._write(bytes(gap * FRAME))
        elif gap < -GAP_FRAMES:
            raw = raw[-gap * FRAME :]  # 이미 적은 시각과 겹친 앞부분은 버린다
        self._write(raw)

    def _write(self, raw: bytes) -> None:
        # 길이를 매번 머리글에 적지 않는다 (파일이 커지면 느려진다). 닫을 때 한 번 적는다
        self._wav.writeframesraw(raw)
        self.frames += len(raw) // FRAME

    def close(self) -> None:
        self._wav.close()


class GameAudio:
    """녹화와 함께 켜고 끄는 소리 녹음. 실패해도 화면 녹화에는 영향을 주지 않는다."""

    def __init__(
        self,
        path: Path,
        clock_ms: Callable[[], int],
        find_pid: Callable[[], int | None] = find_game_pid,
        connect: Callable[[int], _Loopback] = _Loopback,
    ) -> None:
        self.path, self._clock = path, clock_ms
        self._find, self._connect = find_pid, connect
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.started_t_ms: int | None = None
        self.frames, self.heard = 0, False
        self.error: str | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        link = track = None
        try:
            pid = self._find()
            if pid is None:
                raise OSError("게임 프로세스를 찾지 못함")
            link = self._connect(pid)
            self.started_t_ms, now = self._clock(), time.perf_counter_ns()
            track = AudioTrack(self.path, now)
            last = False
            while not last:
                last = self._stop.wait(0.02)
                for at, raw in link.read():
                    track.add(at, raw)
                    self.heard = self.heard or any(raw)
        except Exception as e:  # noqa: BLE001 - 소리가 안 돼도 화면 녹화는 계속한다
            if not self._stop.is_set():
                self.error = f"{type(e).__name__}: {e}"
        finally:
            if track is not None:
                track.close()
                self.frames = track.frames
            if link is not None:
                try:
                    link.close()
                except OSError:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


def add_sound(
    ffmpeg: str, video: Path, sound: Path, offset_ms: int, timeout_s: float = 900
) -> None:
    """영상은 다시 압축하지 않고 소리만 붙인다. 다 됐을 때만 원래 파일과 바꾼다.

    offset_ms: 소리 0초가 영상의 몇 ms 인지. 음수면 그만큼 앞을 잘라 낸다.
    """
    making = video.with_name("with_sound.mp4")
    shift = (
        f"adelay={offset_ms}:all=1"
        if offset_ms >= 0
        else f"atrim=start={-offset_ms / 1000:.3f},asetpts=PTS-STARTPTS"
    )
    # copyts: 첫 화면의 시각을 그대로 둔다. 안 쓰면 영상이 조금 당겨져 사건·마우스와 어긋난다
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-copyts"]
    cmd += ["-i", str(video), "-i", str(sound)]
    cmd += ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", shift]
    cmd += ["-c:a", "aac", "-b:a", "192k", str(making)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0
    )
    try:
        r = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=timeout_s,
            creationflags=flags,
        )
        if r.returncode:
            raise OSError(r.stderr.decode("utf-8", "replace")[-300:])
        # 소리를 붙인 파일이 원래 영상보다 눈에 띄게 작으면 잘린 것이므로 바꾸지 않는다
        if making.stat().st_size < video.stat().st_size * 0.95:
            raise OSError("소리를 붙인 영상이 원래보다 작음")
        making.replace(video)
    finally:
        making.unlink(missing_ok=True)

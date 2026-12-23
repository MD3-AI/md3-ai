"""종료된 한국 서버 경기의 녹화본과 로컬 리플레이를 찾는다."""

import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from chronos.paths import artifact_root
from chronos.recording.session_format import (
    SESSION_FILE,
    VIDEO_FILE,
    RecordingStatus,
    load_session,
)
from chronos.schemas.contracts import SyncStatus


def is_local(request: Request) -> bool:
    return bool(
        request.client
        and request.client.host in {"127.0.0.1", "::1", "testclient"}
        and request.url.hostname in {"127.0.0.1", "localhost", "::1"}
        and request.headers.get("sec-fetch-site") not in {"cross-site", "same-site"}
        and not any(
            h in request.headers
            for h in ("forwarded", "x-forwarded-for", "x-forwarded-host")
        )
    )


def local_only(request: Request):
    if not is_local(request):
        raise HTTPException(403, "로컬 재생만 지원합니다.")


router = APIRouter(dependencies=[Depends(local_only)])
HEADERS = {
    "Cache-Control": "private, no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


def replays_dir() -> Path:
    documents = Path.home() / "Documents"
    if os.name == "nt":
        import ctypes

        # CSIDL_PERSONAL은 OneDrive로 이동된 문서 폴더도 반영한다.
        buffer = ctypes.create_unicode_buffer(260)
        if (
            ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0
            and buffer.value
        ):
            documents = Path(buffer.value)
    return documents / "League of Legends" / "Replays"


def _file(path: Path) -> bool:
    return not path.is_symlink() and path.is_file() and path.stat().st_size > 0


def highlights():
    folder = replays_dir().parent / "Highlights"
    if not folder.is_dir() or folder.resolve() != folder:
        return
    for path in folder.iterdir():
        try:
            if (
                path.suffix.lower() in {".webm", ".mp4"}
                and _file(path)
                and path.resolve() == path
            ):
                yield path
        except OSError:
            continue


@router.get("/highlights")
def list_highlights():
    items = []
    try:
        for path in highlights():
            stat = path.stat()
            items.append(
                {
                    "name": path.name,
                    "size": stat.st_size,
                    "modified": int(stat.st_mtime * 1000),
                }
            )
    except OSError as exc:
        raise HTTPException(503, "하이라이트 폴더를 읽을 수 없습니다.") from exc
    items.sort(key=lambda item: item["modified"], reverse=True)
    return JSONResponse(items, headers=HEADERS)


@router.api_route("/highlights/{name}", methods=["GET", "HEAD"])
def read_highlight(name: str):
    for path in highlights():
        if path.name == name:
            return FileResponse(
                path, media_type="video/" + path.suffix[1:].lower(), headers=HEADERS
            )
    raise HTTPException(404, "하이라이트를 찾을 수 없습니다.")


def find_video(mid: str) -> tuple[Path, float | None] | None:
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        return None
    root = artifact_root().resolve()
    direct = root / "videos" / f"{mid}.mp4"
    if direct.resolve().parent == root / "videos" and _file(direct):
        return direct, None

    folders = root / "recordings"
    if not folders.is_dir() or folders.resolve() != folders:
        return None
    for folder in sorted(folders.glob("rec_*"), reverse=True):
        try:
            if folder.resolve() != folder or not _file(folder / SESSION_FILE):
                continue
            session = load_session(folder)
            video = folder / VIDEO_FILE
            if (
                session.status != RecordingStatus.COMPLETED
                or session.game.match_id != mid
                or session.session_id != folder.name
                or session.video.relative_path != video.relative_to(root).as_posix()
                or not _file(video)
            ):
                continue
            offset = (
                session.sync.game_time_offset_ms
                if session.sync.status == SyncStatus.ALIGNED
                else None
            )
            return video, offset
        except (OSError, ValueError, RuntimeError):
            continue
    return None


@router.api_route("/history/{mid}/video", methods=["GET", "HEAD"])
def match_video(mid: str):
    found = find_video(mid)
    if found is None:
        raise HTTPException(404, "연결된 MP4가 없습니다.")
    path, offset = found
    headers = HEADERS.copy()
    if offset is not None:
        headers["X-Video-Offset-Ms"] = str(offset)
    return FileResponse(path, media_type="video/mp4", headers=headers)


def game_path() -> Path:
    base = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    settings = (
        base
        / "Riot Games/Metadata/league_of_legends.live/league_of_legends.live.product_settings.yaml"
    )
    roots = [Path(r"C:\Riot Games\League of Legends")]
    try:
        for line in settings.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("product_install_full_path:"):
                root = Path(json.loads(line.partition(":")[2].strip()))
                if root.is_absolute() and len(root.drive) == 2:
                    roots.insert(0, root)
                break
    except (ValueError, OSError, TypeError):
        pass
    for root in roots:
        exe = root / "Game/League of Legends.exe"
        if _file(exe):
            return exe
    return roots[0] / "Game/League of Legends.exe"


GAME = game_path() if os.name == "nt" else None


def replay_file(mid: str) -> Path | None:
    if not re.fullmatch(r"KR_[0-9]{1,20}", mid):
        return None
    folder = replays_dir()
    for name in (mid.replace("_", "-"), mid):
        path = folder / f"{name}.rofl"
        if _file(path):
            return path
    return None


def patch(version: str) -> str | None:
    if re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+){0,2}", version):
        return ".".join(version.split(".")[:2])
    return None


@lru_cache(maxsize=2)
def installed_patch(modified_ns: int) -> str | None:
    """고정 설치 파일의 서명과 버전을 확인한다. 파일 변경 시 다시 읽는다."""
    shell = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    result = subprocess.run(
        [
            str(shell),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            (
                "$p=$env:CHRONOS_LOL_EXE; $s=Get-AuthenticodeSignature -LiteralPath $p; "
                "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject.StartsWith('CN=\"Riot Games, Inc.\"')) "
                "{(Get-Item -LiteralPath $p).VersionInfo.FileVersion}"
            ),
        ],
        env={**os.environ, "CHRONOS_LOL_EXE": str(GAME), "RIOT_API_KEY": ""},
        check=True,
        capture_output=True,
        timeout=8,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return patch(result.stdout.decode("ascii", errors="ignore").strip())


def playback_kind(mid: str, version: str) -> str:
    try:
        if find_video(mid):
            return "video"
        present = replay_file(mid)
        if not GAME or not _file(GAME):
            return "no_client" if present else "missing"
        installed = installed_patch(GAME.stat().st_mtime_ns)
        if not installed or not patch(version):
            return "unverified"
        if installed != patch(version):
            return "expired"
        return "replay" if present else "missing"
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return "unverified"


@router.post("/history/{mid}/open-replay", status_code=202)
def open_replay(mid: str, version: str, request: Request):
    if (
        request.headers.get("origin") != str(request.base_url).rstrip("/")
        or request.headers.get("x-chronos-play") != "replay"
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        raise HTTPException(403, "로컬 화면에서만 리플레이를 열 수 있습니다.")
    if playback_kind(mid, version) != "replay":
        raise HTTPException(
            409, "리플레이 파일과 패치가 맞는지 확인하고 전적을 다시 검색하세요."
        )
    path = replay_file(mid)
    if not path:
        raise HTTPException(404, "리플레이 파일이 없습니다.")
    try:
        subprocess.Popen(
            [
                str(GAME),
                str(path),
                f"-GameBaseDir={GAME.parent.parent}",
                "-Region=KR",
                "-PlatformID=KR",
                "-Locale=ko_KR",
            ],
            cwd=GAME.parent,
            env={
                k: v
                for k, v in os.environ.items()
                if k.upper() not in {"RIOT_API_KEY", "LLM_API_KEY"}
            },
        )
    except OSError as exc:
        raise HTTPException(
            503, "LoL 클라이언트에서 이 경기의 리플레이를 열어주세요."
        ) from exc
    return {"status": "launch_requested"}

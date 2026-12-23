#!/usr/bin/env bash
# WSL 에서 Windows 녹화 관제 실행기(start_recorder.bat)를 부르는 바로가기.
# 녹화(화면 캡처·입력)는 Windows 에서만 되므로 실제 실행은 Windows 쪽에서 한다.
# 예: ./start_recorder.sh --demo --port 8766
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v cmd.exe >/dev/null 2>&1; then
  echo "cmd.exe 를 찾을 수 없습니다. WSL 에서만 쓰는 바로가기입니다 (Windows 는 start_recorder.bat 더블클릭)." >&2
  exit 1
fi
bat="$(wslpath -w "$here/start_recorder.bat")"
# cmd.exe 는 WSL 폴더(UNC)를 작업 폴더로 못 써서 경고가 나므로 Windows 폴더에서 실행한다
cd /mnt/c
exec cmd.exe /c "$bat" "$@"

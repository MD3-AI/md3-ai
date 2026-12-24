"""전적 조회를 위한 로컬 설정 창."""

from pathlib import Path

from dotenv import set_key


def save_key(path, value):
    key = value.strip()
    if (
        not key.startswith("RGAPI-")
        or len(key) <= 6
        or not all(c.isascii() and (c.isalnum() or c == "-") for c in key)
    ):
        raise ValueError("RGAPI-로 시작하는 키를 따옴표 없이 입력하세요.")
    if path.is_symlink():
        raise OSError("설정 경로를 확인하세요.")
    set_key(path, "RIOT_API_KEY", key, quote_mode="never")
    set_key(path, "RIOT_API_ENABLED", "true", quote_mode="never")


def main():
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    while True:
        key = simpledialog.askstring(
            "Chronos Coach · 전적 자동 연결",
            "Riot API 키를 한 번 입력하세요.\n프로젝트 .env에 평문으로 저장됩니다.\nGit 제외 대상이며 OneDrive는 동기화할 수 있습니다.",
            show="*",
            parent=root,
        )
        if key is None:
            break
        try:
            save_key(Path(__file__).resolve().with_name(".env"), key)
        except ValueError as exc:
            messagebox.showerror("입력 확인", str(exc), parent=root)
            continue
        except OSError:
            messagebox.showerror(
                "저장 실패", ".env 파일 권한을 확인하세요.", parent=root
            )
            break
        messagebox.showinfo(
            "설정 완료",
            "키를 저장했습니다. 전적 검색 페이지를 새로고침하세요.",
            parent=root,
        )
        break
    root.destroy()


if __name__ == "__main__":
    main()

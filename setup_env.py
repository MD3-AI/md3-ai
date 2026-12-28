"""VS Code에서 ▶ 실행하면 chronos312 환경을 준비한다."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

NAME, VERSION = "chronos312", "3.12.10"
PACKAGES = [
    "SQLAlchemy==2.0.59",
    "fastapi==0.168.3",
    "uvicorn==0.58.0",
    "python-dotenv==1.2.4",
    "httpx2==2.18.1",
    "ruff==0.17.8",
    "pydantic==2.14.4",
    "numpy==2.5.5",
    "opencv-python-headless==4.14.0.94",
    "PyYAML==6.0.5",
    "pytest==9.2.0",
]
ROOT = Path(__file__).resolve().parent


MODEL = "qwen3:8b"


def setup_model():
    """로컬 Ollama에 모델이 없을 때만 내려받는다."""
    binary = shutil.which("ollama")
    if not binary:
        print("Ollama 설치 후 실행하세요: https://ollama.com/download")
        return False
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:11434")
    try:

        def installed():
            listing = subprocess.check_output(
                [binary, "list"], env=env, timeout=20, encoding="utf8", errors="replace"
            )
            return any(line.split()[:1] == [MODEL] for line in listing.splitlines())

        if installed():
            print(f"{MODEL} 설치 확인 완료. 다운로드를 건너뜁니다.")
            return True
        print(f"{MODEL} 다운로드 시작 (약 5.2 GB)", flush=True)
        subprocess.check_call([binary, "pull", MODEL], env=env)
        if installed():
            print(f"{MODEL} 설치 완료")
            return True
    except (OSError, subprocess.SubprocessError):
        print("로컬 Ollama 실행 상태, 인터넷 연결과 디스크 여유 공간을 확인하세요.")
    return False


def main():
    os.environ.pop("PYTHONPATH", None)
    os.environ.pop("PYTHONHOME", None)
    os.environ["PYTHONNOUSERSITE"] = "1"
    binary = "Scripts/conda.exe" if os.name == "nt" else "bin/conda"
    conda = os.getenv("CONDA_EXE")
    if not conda or not Path(conda).is_file():
        conda = shutil.which(Path(binary).name)
    if not conda:
        roots = [Path.home(), Path(sys.prefix), Path(sys.prefix).parent.parent]
        if os.name == "nt":
            roots.extend(
                Path(os.environ[k])
                for k in ("ProgramData", "LOCALAPPDATA", "ProgramFiles")
                if os.getenv(k)
            )
        else:
            roots.append(Path("/opt"))
        paths = (
            root / d / binary
            for root in roots
            for d in ("", "anaconda3", "miniconda3", "miniforge3", "conda")
        )
        conda = next((p for p in paths if p.is_file()), None)
    if not conda:
        sys.exit("Conda를 찾을 수 없습니다. Conda 터미널에서 VS Code를 열어 주세요.")

    info = json.loads(subprocess.check_output([conda, "info", "--json"]))
    if not any((Path(d) / NAME).exists() for d in info["envs_dirs"]):
        subprocess.check_call(
            [
                conda,
                "create",
                "-y",
                "-n",
                NAME,
                "--override-channels",
                "-c",
                "conda-forge",
                f"python={VERSION}",
                "pip",
            ]
        )
    subprocess.check_call(
        [
            conda,
            "run",
            "--no-capture-output",
            "-n",
            NAME,
            "python",
            str(Path(__file__).resolve()),
            "--install",
        ],
        cwd=ROOT,
    )


def install():
    os.chdir(ROOT)
    if Path(sys.prefix).name != NAME or sys.version.split()[0] != VERSION:
        sys.exit(f"{NAME} 환경에 Python {VERSION}이 필요합니다.")
    python = [sys.executable, "-m"]
    project = (ROOT / "src/chronos").is_dir() and (ROOT / "pyproject.toml").is_file()
    extra = ["-e", ".[dev]"] if project else []
    subprocess.check_call(python + ["pip", "install", "-q", *PACKAGES, *extra])
    subprocess.check_call(python + ["pip", "check"])
    if project and (ROOT / "tests/unit").is_dir():
        subprocess.check_call(
            python + ["pytest", "tests", "-q", "-p", "no:cacheprovider"]
        )
    print(f"SUCCESS - {NAME} (Python {VERSION})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--install", action="store_true", help=argparse.SUPPRESS)
    options.add_argument(
        "--model-only", action="store_true", help="로컬 코칭 모델만 설치"
    )
    options.add_argument("--skip-model", action="store_true", help="모델 다운로드 생략")
    args = parser.parse_args()
    if args.install:
        install()
    elif args.model_only:
        sys.exit(0 if setup_model() else 1)
    else:
        main()
        if (
            not args.skip_model
            and (ROOT / "src/chronos").is_dir()
            and not setup_model()
        ):
            print(
                "기본 환경은 설치됐습니다. 모델 재시도: python setup_env.py --model-only"
            )

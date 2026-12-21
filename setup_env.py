"""VS Code에서 ▶ 실행하면 chronos312 환경을 준비한다."""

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
    if sys.argv[1:] == ["--install"]:
        install()
    else:
        main()

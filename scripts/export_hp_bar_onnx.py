"""체력바 YOLO 가중치(.pt) → 앱에서 쓰는 ONNX. Ultralytics 가 있는 학습 환경에서 실행한다.

  python scripts/export_hp_bar_onnx.py <best.pt> --output <저장소 밖>/hp_bars.onnx

onnx 패키지가 필요하다. 결과는 로컬 전용이며 커밋·공유하지 않는다 (*.onnx 는 Git 제외).
앱은 .env 의 CHRONOS_HP_MODEL 에 적은 경로를 읽는다.
"""

import argparse
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

SIZE = (736, 1280)  # chronos.vision.onnx_health_bars 의 INPUT_H, INPUT_W 와 같아야 한다


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("weights", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.output.exists():
        ap.error("이미 있는 파일에는 저장하지 않습니다")
    from ultralytics import YOLO

    with TemporaryDirectory() as tmp:
        copy = Path(shutil.copy(args.weights, tmp))
        made = YOLO(str(copy)).export(
            format="onnx", imgsz=SIZE, opset=17, simplify=False, device="cpu"
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(made, args.output)
    print(args.output)


if __name__ == "__main__":
    main()

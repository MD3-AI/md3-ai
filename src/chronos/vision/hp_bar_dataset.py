"""Label Studio 체력바 라벨 → YOLO 학습 데이터 변환 (Role A).

- 클래스: 0 self_hp_bar(나), 1 ally_hp_bar(팀), 2 enemy_hp_bar(상대). 순서를 바꾸면 이전 모델과 안 맞는다.
- 점(한 번 클릭)은 `hp_bar_shapes.box_from_point` 로 고정 크기 박스, 박스는 그대로 쓴다.
- Label Studio 가 화면 표시 이름(나/팀/상대)으로 저장한 라벨도 클래스 이름으로 맞춘다.
- 나누기는 세션(경기) 단위가 기본. 경기가 하나뿐일 때만 교전 단위(--split-by fight)를 쓴다.
  교전 단위는 같은 경기라 화면이 비슷해서 평가 점수가 부풀 수 있다 (참고용).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from chronos.vision.hp_bar_shapes import Box, box_from_point

CLASSES = ("self_hp_bar", "ally_hp_bar", "enemy_hp_bar")
ALIASES = {
    "나": "self_hp_bar",
    "팀": "ally_hp_bar",
    "상대": "enemy_hp_bar",
    "모름": "unknown_hp_bar",
}
SKIP_FLAGS = {"not_in_game"}  # 이 메모가 붙은 그림은 데이터에서 뺀다
MIN_BOX_PX = 4.0  # 화면 끝에서 잘려 이보다 좁은 박스는 버린다


@dataclass
class LabeledImage:
    task_id: int
    image: str  # Label Studio 그림 주소 (/data/local-files/?d=...)
    session_id: str
    fight_id: str
    width: int
    height: int
    boxes: list[tuple[int, Box]] = field(
        default_factory=list
    )  # (클래스 번호, 픽셀 박스)
    skip_reason: str | None = None  # 값이 있으면 데이터에서 뺌


def normalize_label(name: str) -> str:
    return ALIASES.get(name, name)


def _region_box(value: dict, kind: str, w: int, h: int) -> Box | None:
    if kind == "keypointlabels":
        return box_from_point(value["x"] * w / 100, value["y"] * h / 100, w, h)
    if kind == "rectanglelabels":
        x0, y0 = value["x"] * w / 100, value["y"] * h / 100
        x1, y1 = x0 + value["width"] * w / 100, y0 + value["height"] * h / 100
        return (max(0.0, x0), max(0.0, y0), min(float(w), x1), min(float(h), y1))
    return None


def parse_task(task: dict) -> LabeledImage | None:
    """Label Studio 내보내기 작업 1개 → LabeledImage. 사람 라벨이 없으면 None."""
    anns = [a for a in task.get("annotations", []) if not a.get("was_cancelled")]
    if not anns:
        return None
    ann = max(anns, key=lambda a: a.get("updated_at") or a.get("created_at") or "")
    data = task["data"]
    out = LabeledImage(
        task_id=task["id"],
        image=data["image"],
        session_id=data.get("session_id", "unknown"),
        fight_id=data.get("fight_id", "unknown"),
        width=0,
        height=0,
    )
    for r in ann["result"]:
        kind = r.get("type")
        v = r.get("value", {})
        if kind == "choices" and SKIP_FLAGS & set(v.get("choices", [])):
            out.skip_reason = "not_in_game"
        if kind not in ("keypointlabels", "rectanglelabels"):
            continue
        w, h = int(r["original_width"]), int(r["original_height"])
        out.width, out.height = w, h
        label = normalize_label(v[kind][0])
        if label not in CLASSES:
            out.skip_reason = out.skip_reason or f"label:{label}"  # 모름 등: 그림째 뺌
            continue
        box = _region_box(v, kind, w, h)
        if box and box[2] - box[0] >= MIN_BOX_PX and box[3] - box[1] >= MIN_BOX_PX:
            out.boxes.append((CLASSES.index(label), box))
    return out


def yolo_lines(img: LabeledImage) -> list[str]:
    """YOLO txt 줄: `클래스 cx cy w h` (그림 대비 0~1)."""
    lines = []
    for cls, (x0, y0, x1, y1) in img.boxes:
        cx, cy = (x0 + x1) / 2 / img.width, (y0 + y1) / 2 / img.height
        bw, bh = (x1 - x0) / img.width, (y1 - y0) / img.height
        lines.append(f"{cls} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")
    return lines


def assign_splits(
    images: list[LabeledImage],
    *,
    by: str = "session",
    val: set[str] | frozenset[str] = frozenset(),
    test: set[str] | frozenset[str] = frozenset(),
    every: int = 7,
) -> dict[int, str]:
    """task_id → train/val/test.

    by="session": val·test 에 적은 세션 ID 만 그쪽으로, 나머지는 train.
      같은 세션을 val·test 에 모두 적으면 그 경기의 교전을 번갈아 나눈다 (학습에 없는 경기 1개로 둘 다 할 때).
    by="fight": 교전을 시간 순서로 늘어놓고 every 개마다 하나씩 val, test (나머지 train).
    """
    if len({i.task_id for i in images}) != len(images):
        raise ValueError(
            "task_id 가 겹침: 여러 내보내기를 합칠 때는 번호를 새로 매길 것"
        )
    if by == "session":
        # val·test 에 같이 적은 세션은 교전을 번갈아 val, test 로 (train 에는 안 들어감)
        shared = sorted(
            {(i.session_id, i.fight_id) for i in images if i.session_id in val & test}
        )
        half = {k: "val" if n % 2 == 0 else "test" for n, k in enumerate(shared)}
        split_of = {}
        for i in images:
            rest = "val" if i.session_id in val else "test" if i.session_id in test else "train"  # fmt: skip
            split_of[i.task_id] = half.get((i.session_id, i.fight_id), rest)
        return split_of
    if by != "fight":
        raise ValueError(f"알 수 없는 나누기 방식: {by}")
    keys = sorted({(i.session_id, i.fight_id) for i in images})
    split_of = {}
    for n, k in enumerate(keys):
        r = n % every
        split_of[k] = (
            "val" if r == every // 2 else "test" if r == every - 1 else "train"
        )
    return {i.task_id: split_of[(i.session_id, i.fight_id)] for i in images}

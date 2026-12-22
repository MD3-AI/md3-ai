"""점(아이콘 중심) 탐지 평가: 정답 점과 탐지 점을 짝짓고 정밀도·재현율을 계산한다 (Role A).

짝짓기 규칙: 두 점 거리가 max_dist_px 이하이면 같은 아이콘 후보. 가까운 쌍부터 1:1 로 짝짓는다.
  - 정밀도(precision) = 탐지한 점 중 정답과 짝지어진 비율 ("찾은 것 중 맞은 것")
  - 재현율(recall)    = 정답 점 중 탐지와 짝지어진 비율 ("정답 중 찾은 것")
  - 팀 색 일치율      = 짝지어진 것 중 팀 색까지 같은 비율
겹침 구분: 정답 점끼리 거리가 overlap_dist_px 보다 가까우면 '붙어 있는 아이콘' 으로 따로 센다.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class LabeledPoint:
    cx: float
    cy: float
    label: str


@dataclass
class PointEvalResult:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    label_match: int = 0
    # 그룹별 [찾음, 정답 수]: 'single' / 'overlap' / 라벨 이름
    recall_groups: dict[str, list[int]] = field(
        default_factory=lambda: defaultdict(lambda: [0, 0])
    )

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 0.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    @property
    def label_accuracy(self) -> float:
        return self.label_match / self.tp if self.tp else 0.0

    def group_recall(self, name: str) -> float:
        found, total = self.recall_groups.get(name, [0, 0])
        return found / total if total else 0.0


def match_points(
    gt: list[LabeledPoint], pred: list[LabeledPoint], max_dist_px: float
) -> list[tuple[int, int]]:
    """가까운 쌍부터 1:1 로 짝지은 (정답 번호, 탐지 번호) 목록."""
    pairs = sorted(
        (math.hypot(g.cx - q.cx, g.cy - q.cy), i, j)
        for i, g in enumerate(gt)
        for j, q in enumerate(pred)
    )
    used_g: set[int] = set()
    used_p: set[int] = set()
    matched = []
    for d, i, j in pairs:
        if d > max_dist_px:
            break
        if i in used_g or j in used_p:
            continue
        used_g.add(i)
        used_p.add(j)
        matched.append((i, j))
    return matched


def count_comparison(
    gt_by_image: Mapping[str, list[LabeledPoint]],
    pred_by_image: Mapping[str, list[LabeledPoint]],
    *,
    label: str,
    images: Iterable[str] | None = None,
) -> dict[str, list[str]]:
    """그림별로 한 라벨의 '개수' 만 비교한다 (위치는 안 봄).

    분석이 "보이는 적 수" 를 쓸 때 중요한 값이다.
      - same:  정답과 같은 수
      - under: 적게 셈 (놓침) → '최소 N명' 으로 쓰면 안전한 쪽
      - over:  많이 셈 (오탐) → 없는 적을 세게 되므로 위험한 쪽
    반환값: {"same": [그림 이름...], "under": [...], "over": [...]}
    """
    out: dict[str, list[str]] = {"same": [], "under": [], "over": []}
    for name in images if images is not None else gt_by_image:
        n_gt = sum(p.label == label for p in gt_by_image.get(name, []))
        n_pred = sum(p.label == label for p in pred_by_image.get(name, []))
        key = "same" if n_pred == n_gt else ("under" if n_pred < n_gt else "over")
        out[key].append(name)
    return out


def evaluate_points(
    gt_by_image: Mapping[str, list[LabeledPoint]],
    pred_by_image: Mapping[str, list[LabeledPoint]],
    *,
    max_dist_px: float,
    overlap_dist_px: float,
    images: Iterable[str] | None = None,
) -> PointEvalResult:
    """여러 그림을 합쳐 평가한다. 탐지가 없는 그림은 빈 목록으로 본다."""
    res = PointEvalResult()
    for name in images if images is not None else gt_by_image:
        gt = gt_by_image.get(name, [])
        pred = pred_by_image.get(name, [])
        matched = match_points(gt, pred, max_dist_px)
        found = {i for i, _ in matched}
        res.tp += len(matched)
        res.fn += len(gt) - len(matched)
        res.fp += len(pred) - len(matched)
        res.label_match += sum(gt[i].label == pred[j].label for i, j in matched)
        for i, g in enumerate(gt):
            crowded = any(
                k != i and math.hypot(g.cx - o.cx, g.cy - o.cy) < overlap_dist_px
                for k, o in enumerate(gt)
            )
            for group in ("overlap" if crowded else "single", g.label):
                res.recall_groups[group][1] += 1
                res.recall_groups[group][0] += i in found
    return res

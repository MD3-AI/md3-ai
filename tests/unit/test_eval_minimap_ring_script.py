"""평가 명령(scripts/eval_minimap_ring.py)의 데이터 나누기 규칙 테스트.

실제 데이터 없이 규칙만 확인한다. 같은 한타는 항상 같은 쪽(tune/hold)에 들어가야 한다.
"""

import importlib.util

import pytest

from chronos.paths import ROOT


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "eval_minimap_ring", ROOT / "scripts" / "eval_minimap_ring.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scene_split_rules():
    split = _load_script().scene_split
    # 한타: 번호 홀수 = tune, 짝수 = hold (그림 시각과 무관)
    assert split("fight_01", 184) == "tune"
    assert split("fight_02", 590) == "hold"
    assert split("fight_07", 1180) == split("fight_07", 1183) == "tune"
    # 일반 장면: 짝수 분 = tune, 홀수 분 = hold
    assert split("uniform_60s", 240) == "tune"  # 4분
    assert split("uniform_60s", 60) == "hold"  # 1분
    with pytest.raises(ValueError):
        split("random", 10)

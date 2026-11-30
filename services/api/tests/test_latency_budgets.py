"""The latency budgets the preview probe checks (scripts/coach_latency.py --check)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "coach_latency.py"


def _probe():
    spec = importlib.util.spec_from_file_location("coach_latency", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _turn(label: str, wall: float, words: float) -> dict:
    return {"label": label, "wall_ms": round(wall * 1000), "first_words_ms": round(words * 1000)}


def test_a_turn_over_its_budget_is_named_by_its_median():
    probe = _probe()
    runs = [
        [_turn("recap message: 'x'", 5, 2), _turn("chat: 'swap'", 30, 3)],
        [_turn("recap message: 'x'", 12, 9), _turn("chat: 'swap'", 8, 3)],
        [_turn("recap message: 'x'", 6, 2), _turn("chat: 'swap'", 9, 4)],
    ]
    # One slow run doesn't fail a turn; the median does.
    assert probe.over_budget(runs) == []
    runs[2][1] = _turn("chat: 'swap'", 12, 7)
    assert probe.over_budget(runs) == ["chat: 'swap': wall 12.0s > 10s"]


def test_the_budgets_are_what_the_work_promised():
    probe = _probe()
    assert probe.BUDGETS["chat"]["wall"] <= 10 and probe.BUDGETS["chat"]["first_words"] <= 6
    assert probe.BUDGETS["recap message"]["wall"] <= 8

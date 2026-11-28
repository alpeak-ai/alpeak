"""Known product gaps, pinned as strict expected failures.

A scenario expectation that the product does not meet yet is marked with `gap(...)`
instead of being left out: the suite stays green, the gap stays visible in every run
(`pytest -rx` lists them with their reason), and because the mark is *strict* the test
turns red the day the behaviour is fixed — prompting whoever fixed it to delete the mark
so the expectation becomes a regular, protecting test.

Never use `gap` to hide a regression in something that used to work.
"""

from __future__ import annotations

import pytest


def gap(reason: str, design: str) -> pytest.MarkDecorator:
    """`design` names the DESIGN.md section the expectation comes from."""
    return pytest.mark.xfail(strict=True, reason=f"KNOWN GAP ({design}): {reason}")

# Maple Tracker — © 2026 TonyWeng25. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE).
"""EXP table helpers: level <-> cumulative EXP, EXP %, projections."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

MAX_LEVEL = 300


@lru_cache(maxsize=1)
def exp_to_next() -> dict[int, int]:
    """EXP required to go from level L to L+1 (L = 1..299)."""
    raw = json.loads((Path(__file__).parent / "exp_table.json").read_text())
    return {int(k): int(v) for k, v in raw["exp_to_next_level"].items()}


@lru_cache(maxsize=1)
def cumulative_at_level() -> dict[int, int]:
    """Total EXP earned when a character *reaches* level L (level 1 = 0)."""
    table, out, total = exp_to_next(), {1: 0}, 0
    for lvl in range(1, MAX_LEVEL):
        total += table[lvl]
        out[lvl + 1] = total
    return out


def total_exp(level: int, exp_in_level: int) -> int:
    """Lifetime EXP = EXP needed to reach `level` + EXP inside the level."""
    return cumulative_at_level()[level] + int(exp_in_level or 0)


def exp_pct(level: int, exp_in_level: int) -> float | None:
    """Progress inside the current level, 0-100. None at level 300."""
    if level >= MAX_LEVEL:
        return None
    return round(100 * int(exp_in_level or 0) / exp_to_next()[level], 3)


def level_decimal(level: int, exp_in_level: int) -> float:
    """294 + 55.6 % -> 294.556 (handy for plots)."""
    pct = exp_pct(level, exp_in_level)
    return float(level) if pct is None else round(level + pct / 100, 4)


def level_from_total(total: int) -> tuple[int, int]:
    """Inverse of total_exp: returns (level, exp_in_level)."""
    cum = cumulative_at_level()
    lvl = 1
    for candidate in range(MAX_LEVEL, 0, -1):
        if total >= cum[candidate]:
            lvl = candidate
            break
    return lvl, total - cum[lvl]


def exp_remaining(level: int, exp_in_level: int, target_level: int) -> int:
    """EXP still needed to reach `target_level`."""
    if level >= target_level:
        return 0
    return cumulative_at_level()[target_level] - total_exp(level, exp_in_level)

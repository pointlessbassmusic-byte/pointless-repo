"""Stake ladder: order size follows an arm's MEASURED edge, never a model's
confidence in one bet.

Why this shape (docs/EDGE_BUCKETS_2026-12-21.md, ledger 2026-12-21 FAIL):
sizing by |model - price| loses on every source this repo has, and on the
cleanest one (DraftKings vs Polymarket US) return FALLS as the gap grows.
What the data can vouch for is an arm's closing-line value on its own real
fills. So the size steps up only as that record grows and stays positive,
and steps down -- to a probe, then off -- the moment it weakens.

Rules, in order (every one can only hold or lower the stake):

* ladder disabled -> the arm's base stake, as before.
* fewer than `first_gate` CLV-graded fills -> base: still accruing evidence.
* mean CLV <= 0 over the whole record -> 0 (off).
* CLV 95% lower bound <= 0, or the most recent `recent_window` graded fills
  average <= 0 -> one step BELOW base (`down`): new risk shrinks and the arm
  only quotes the side that reduces what it already holds (bot/touch.py).
* realised PnL < 0 -> base: a positive CLV record that has not yet paid
  does not earn a bigger size.
* otherwise -> the largest step whose gate the graded count has passed,
  never below base and never above `max_stake`.

The ladder sets the size of ONE order. Budgets per arm (bot/portfolio.py)
and the per-market, per-sport and total caps (bot/risk.py, config) still
bound what the arm can hold; the ladder never raises any of them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# (stake in dollars, graded fills needed with a positive record)
DEFAULT_STEPS: tuple[tuple[float, int], ...] = (
    (0.25, 0), (0.5, 0), (1.0, 0),
    (2.0, 200), (3.0, 300), (5.0, 400), (6.0, 500), (7.0, 650), (8.0, 800),
)

STATE_BASE = "base"
STATE_UP = "up"
STATE_DOWN = "down"
STATE_OFF = "off"


@dataclass
class LadderConfig:
    enabled: bool = False
    max_stake: Optional[float] = None       # None = never above the arm's base
    first_gate: int = 200
    recent_window: int = 200
    recent_min: int = 50
    steps: tuple[tuple[float, int], ...] = field(default=DEFAULT_STEPS)

    @classmethod
    def from_cfg(cls, cfg: dict) -> "LadderConfig":
        raw = dict(cfg.get("ladder", {}) or {})
        steps = raw.get("steps")
        if steps:
            parsed = tuple(sorted((float(s["stake"]), int(s.get("min_graded", 0)))
                                  for s in steps))
        else:
            parsed = DEFAULT_STEPS
        for stake, gate in parsed:
            if stake <= 0 or gate < 0:
                raise ValueError("ladder.steps: stake must be > 0 and min_graded >= 0")
        mx = raw.get("max_stake")
        return cls(
            enabled=bool(raw.get("enabled", False)),
            max_stake=(None if mx is None else float(mx)),
            first_gate=int(raw.get("first_gate", 200)),
            recent_window=int(raw.get("recent_window", 200)),
            recent_min=int(raw.get("recent_min", 50)),
            steps=parsed,
        )


def step_below(base: float, steps: tuple[tuple[float, int], ...]) -> float:
    """The largest ladder step strictly below `base` (0 when none is)."""
    lower = [s for s, _ in steps if s < base - 1e-9]
    return max(lower) if lower else 0.0


def arm_stake(base: float, ev_all: dict, ev_recent: Optional[dict],
              cfg: LadderConfig) -> tuple[float, str, str]:
    """(stake per order, state, reason) for one arm.

    `ev_all` / `ev_recent` are `portfolio.arm_evidence` over the arm's whole
    settled record and over its newest `recent_window` settled bets."""
    if not cfg.enabled:
        return base, STATE_BASE, "ladder off: base stake"
    n = int(ev_all.get("n_clv") or 0)
    if n < cfg.first_gate:
        return base, STATE_BASE, f"accruing evidence ({n}/{cfg.first_gate} graded fills)"
    mean = ev_all.get("mean_clv")
    lo = ev_all.get("clv_lo")
    if mean is None or mean <= 0:
        return 0.0, STATE_OFF, f"off: mean CLV {mean if mean is not None else 'n/a'} <= 0 on {n} fills"
    down = step_below(base, cfg.steps)
    if lo is None or lo <= 0:
        return down, STATE_DOWN, f"down: CLV lower bound {lo} <= 0 on {n} fills"
    if ev_recent is not None:
        rn = int(ev_recent.get("n_clv") or 0)
        rmean = ev_recent.get("mean_clv")
        if rn >= cfg.recent_min and rmean is not None and rmean <= 0:
            return down, STATE_DOWN, f"down: last {rn} fills average CLV {rmean:+.4f} <= 0"
    if float(ev_all.get("pnl") or 0.0) < 0:
        return base, STATE_BASE, "held at base: CLV positive but realised PnL below zero"
    earned = max([s for s, g in cfg.steps if g <= n] or [base])
    ceiling = cfg.max_stake if cfg.max_stake is not None else base
    stake = max(base, min(earned, ceiling))
    if stake > base + 1e-9:
        return stake, STATE_UP, f"up: {n} graded fills, CLV lower bound {lo:+.4f} > 0"
    return base, STATE_BASE, f"at base ({n} graded fills; next step not earned or capped)"

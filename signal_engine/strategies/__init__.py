from __future__ import annotations

from .orb import OpeningRangeBreakout
from .session_breakout import SessionBreakout
from .sweep_reversal import SweepReversal
from .trend_breakout import TrendBreakout
from .v4_scalp import V4Scalp

REGISTRY = {
    "trend_breakout": TrendBreakout,
    "session_breakout": SessionBreakout,
    "orb": OpeningRangeBreakout,
    "sweep_reversal": SweepReversal,
    "v4_scalp": V4Scalp,
}

DEFAULT_BY_MARKET = {
    "crypto": "trend_breakout",
    "forex": "session_breakout",
    "stocks": "orb",
}


def build_strategy(market: str, name: str = None, params: dict = None):
    strategy_name = name or DEFAULT_BY_MARKET.get(market)
    if not strategy_name:
        raise ValueError("no default strategy for market %s" % market)
    cls = REGISTRY.get(strategy_name)
    if not cls:
        raise ValueError("unknown strategy %s (use one of %s)"
                         % (strategy_name, ", ".join(sorted(REGISTRY))))
    return cls(params or {})

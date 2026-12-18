from __future__ import annotations

from typing import Optional

from ..indicators import atr
from ..models import SignalDraft
from ..sessions import session_key, session_minutes
from .base import CandleStrategy


class SessionBreakout(CandleStrategy):
    """Range breakout for 24/5 markets (forex).

    The range is the Asian session (00:00-07:00 UTC). A close above that
    range during London/New York (07:00-17:00 UTC) is the signal. Stop goes
    at the range low; targets are R multiples.
    """

    name = "session_breakout"
    defaults = {
        "range_start_min": 0,
        "range_end_min": 420,
        "entry_end_min": 1020,
        "atr_period": 14,
        # The Asian range spans several hours, so it is normally 5-10x the
        # 15-minute ATR. These bounds are multiples of that same ATR.
        "min_range_atr": 1.5,
        "max_range_atr": 12.0,
        "tp1_r": 1.5,
        "tp2_r": 2.5,
    }

    def warmup(self) -> int:
        return self.params["atr_period"] + 1

    def compute(self, candles) -> dict:
        p = self.params
        ranges = {}
        for candle in candles:
            key = session_key("forex", candle.ts)
            minute = session_minutes("forex", candle.ts)
            if p["range_start_min"] <= minute < p["range_end_min"]:
                if key not in ranges:
                    ranges[key] = [candle.high, candle.low]
                else:
                    ranges[key][0] = max(ranges[key][0], candle.high)
                    ranges[key][1] = min(ranges[key][1], candle.low)
        return {
            "ranges": ranges,
            "atr": atr(candles, p["atr_period"]),
        }

    def evaluate(self, candles, index: int) -> Optional[SignalDraft]:
        p = self.params
        if index < self.warmup() or index == 0:
            return None
        minute = session_minutes("forex", candles[index].ts)
        if not (p["range_end_min"] <= minute < p["entry_end_min"]):
            return None

        ctx = self.context(candles)
        key = session_key("forex", candles[index].ts)
        bounds = ctx["ranges"].get(key)
        volatility = ctx["atr"][index]
        if not bounds or not volatility:
            return None

        range_high, range_low = bounds
        entry = candles[index].close
        if not (candles[index - 1].close <= range_high < entry):
            return None

        width = range_high - range_low
        if not (p["min_range_atr"] * volatility <= width <= p["max_range_atr"] * volatility):
            return None

        risk = entry - range_low
        draft = SignalDraft(
            entry=entry,
            sl=range_low,
            tp1=entry + risk * p["tp1_r"],
            tp2=entry + risk * p["tp2_r"],
            confidence=0.0,
            note="asian range %.5f-%.5f breakout, atr %.5f"
                 % (range_low, range_high, volatility),
            session_key=key,
        )
        if not draft.valid():
            return None

        score = 50.0
        score += min(20.0, (width / volatility) * 10.0)
        score += min(15.0, max(0.0, (entry / range_high - 1.0) * 3000.0))
        draft.confidence = max(0.0, min(95.0, score))
        return draft

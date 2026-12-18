from __future__ import annotations

import math
from typing import Optional

from ..models import SignalDraft
from ..sessions import session_key, to_et
from .base import CandleStrategy


class OpeningRangeBreakout(CandleStrategy):
    """Opening-range breakout for stocks (NYSE, New York time).

    The first `or_minutes` of the session set the range. A close above the
    range high before `entry_end_min` is the signal. Stop goes at the range
    midpoint (rounded down to the cent); targets are 1R and 2R.
    """

    name = "orb"
    defaults = {
        "or_minutes": 15,
        "entry_end_min": 690,  # 11:30 New York
        "vol_mult": 0.0,       # 0 disables the volume filter
        "tp1_r": 1.0,
        "tp2_r": 2.0,
    }

    def warmup(self) -> int:
        return 1

    def compute(self, candles) -> dict:
        p = self.params
        opens_at = 570  # 09:30 New York
        ranges = {}
        for candle in candles:
            et = to_et(candle.ts)
            minute = et.hour * 60 + et.minute
            key = et.date().isoformat()
            if opens_at <= minute < opens_at + p["or_minutes"]:
                entry = ranges.get(key)
                if entry is None:
                    ranges[key] = {"high": candle.high, "low": candle.low,
                                   "volumes": [candle.volume]}
                else:
                    entry["high"] = max(entry["high"], candle.high)
                    entry["low"] = min(entry["low"], candle.low)
                    entry["volumes"].append(candle.volume)
        return {"ranges": ranges}

    def evaluate(self, candles, index: int) -> Optional[SignalDraft]:
        p = self.params
        if index < self.warmup() or index == 0:
            return None

        et = to_et(candles[index].ts)
        minute = et.hour * 60 + et.minute
        opens_at = 570
        if not (opens_at + p["or_minutes"] <= minute < p["entry_end_min"]):
            return None

        key = et.date().isoformat()
        bounds = self.context(candles)["ranges"].get(key)
        if not bounds:
            return None

        range_high = bounds["high"]
        range_low = bounds["low"]
        entry = candles[index].close
        if not (candles[index - 1].close <= range_high < entry):
            return None

        if p["vol_mult"] > 0 and bounds["volumes"]:
            avg_volume = sum(bounds["volumes"]) / len(bounds["volumes"])
            if candles[index].volume < avg_volume * p["vol_mult"]:
                return None

        midpoint = (range_high + range_low) / 2.0
        stop = math.floor(midpoint * 100.0) / 100.0
        risk = entry - stop
        draft = SignalDraft(
            entry=entry,
            sl=stop,
            tp1=entry + risk * p["tp1_r"],
            tp2=entry + risk * p["tp2_r"],
            confidence=0.0,
            note="opening range %.2f-%.2f breakout" % (range_low, range_high),
            session_key=key,
        )
        if not draft.valid():
            return None

        score = 50.0
        width = range_high - range_low
        score += min(20.0, max(0.0, (width / entry) * 2000.0))
        score += min(15.0, max(0.0, (entry / range_high - 1.0) * 3000.0))
        if p["vol_mult"] > 0:
            score += 10.0
        draft.confidence = max(0.0, min(95.0, score))
        return draft

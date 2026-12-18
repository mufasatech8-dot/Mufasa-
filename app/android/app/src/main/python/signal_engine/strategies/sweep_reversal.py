from __future__ import annotations

from typing import Optional

from ..indicators import atr, ema, rsi
from ..models import SignalDraft
from .base import CandleStrategy


class SweepReversal(CandleStrategy):
    """Liquidity-sweep reversal inside an uptrend (long only, 1h crypto).

    Price undercuts the prior 20-bar low but closes back above it on an
    up bar, with RSI washed out and the 200-EMA still rising above price.
    Entered at the bar close; wide 2xATR stop, TP1 at 3xATR — the executor
    books half at +0.75R, moves the stop to breakeven and trails the rest.
    """

    name = "sweep_reversal"
    defaults = {
        "ema_trend": 200,
        "rsi_period": 14,
        "atr_period": 14,
        "sweep_lookback": 20,
        "rsi_max": 45.0,
        "sl_atr": 2.0,
        "tp1_atr": 3.0,
        "tp2_atr": 4.0,
        "atr_pct_min": 0.003,
        "atr_pct_max": 0.08,
    }

    def warmup(self) -> int:
        p = self.params
        return max(p["ema_trend"], p["sweep_lookback"] + 1,
                   p["rsi_period"] + 1, p["atr_period"] + 1)

    def compute(self, candles) -> dict:
        p = self.params
        closes = [c.close for c in candles]
        return {
            "ema": ema(closes, p["ema_trend"]),
            "rsi": rsi(closes, p["rsi_period"]),
            "atr": atr(candles, p["atr_period"]),
        }

    def evaluate(self, candles, index: int) -> Optional[SignalDraft]:
        p = self.params
        if index < self.warmup():
            return None
        ctx = self.context(candles)
        trend = ctx["ema"][index]
        momentum = ctx["rsi"][index]
        volatility = ctx["atr"][index]
        if trend is None or momentum is None or volatility is None:
            return None
        candle = candles[index]
        entry = candle.close
        prior_low = min(c.low for c in
                        candles[index - p["sweep_lookback"]:index])
        atr_pct = volatility / entry if entry else 0.0

        if not (entry > trend and candle.low < prior_low
                and entry > prior_low and entry > candle.open):
            return None
        if momentum > p["rsi_max"]:
            return None
        if not (p["atr_pct_min"] <= atr_pct <= p["atr_pct_max"]):
            return None

        risk = volatility * p["sl_atr"]
        draft = SignalDraft(
            entry=entry,
            sl=entry - risk,
            tp1=entry + volatility * p["tp1_atr"],
            tp2=entry + volatility * p["tp2_atr"],
            confidence=0.0,
            note="sweep %d-bar low, close>ema%d, rsi %.1f, atr %.2f%%"
                 % (p["sweep_lookback"], p["ema_trend"], momentum,
                    atr_pct * 100),
        )
        if not draft.valid():
            return None

        score = 60.0
        score += min(10.0, max(0.0, (entry / trend - 1.0) * 500.0))
        score += min(10.0, max(0.0, (p["rsi_max"] - momentum) * 0.7))
        score += min(10.0, max(0.0, (prior_low - candle.low) / entry * 5000.0))
        if 0.005 <= atr_pct <= 0.04:
            score += 5.0
        draft.confidence = max(0.0, min(95.0, score))
        return draft

from __future__ import annotations

from typing import Optional

from ..indicators import atr, ema, rsi
from ..models import SignalDraft
from .base import CandleStrategy


class TrendBreakout(CandleStrategy):
    """Trend + breakout for 24/7 markets (crypto).

    Long only: fast EMA above slow EMA, close above both, a close above the
    prior N-bar high, RSI in a momentum band, and sane ATR percentage.
    Stop is an ATR multiple; targets are R multiples of that risk.
    """

    name = "trend_breakout"
    defaults = {
        "ema_fast": 20,
        "ema_slow": 50,
        "rsi_period": 14,
        "atr_period": 14,
        "breakout_lookback": 20,
        "rsi_min": 50.0,
        "rsi_max": 75.0,
        "atr_pct_min": 0.001,
        "atr_pct_max": 0.05,
        "sl_atr": 1.5,
        "tp1_r": 1.5,
        "tp2_r": 2.5,
    }

    def warmup(self) -> int:
        p = self.params
        return max(p["ema_slow"], p["breakout_lookback"] + 1,
                   p["rsi_period"] + 1, p["atr_period"] + 1)

    def compute(self, candles) -> dict:
        p = self.params
        closes = [c.close for c in candles]
        return {
            "ema_fast": ema(closes, p["ema_fast"]),
            "ema_slow": ema(closes, p["ema_slow"]),
            "rsi": rsi(closes, p["rsi_period"]),
            "atr": atr(candles, p["atr_period"]),
        }

    def evaluate(self, candles, index: int) -> Optional[SignalDraft]:
        p = self.params
        if index < self.warmup():
            return None
        ctx = self.context(candles)
        fast = ctx["ema_fast"][index]
        slow = ctx["ema_slow"][index]
        momentum = ctx["rsi"][index]
        volatility = ctx["atr"][index]
        if fast is None or slow is None or momentum is None or volatility is None:
            return None

        candle = candles[index]
        entry = candle.close
        prior_high = max(c.high for c in candles[index - p["breakout_lookback"]:index])
        atr_pct = volatility / entry if entry else 0.0

        if not (fast > slow and entry > fast and entry > prior_high):
            return None
        if not (p["rsi_min"] <= momentum <= p["rsi_max"]):
            return None
        if not (p["atr_pct_min"] <= atr_pct <= p["atr_pct_max"]):
            return None

        risk = volatility * p["sl_atr"]
        stop = entry - risk
        draft = SignalDraft(
            entry=entry,
            sl=stop,
            tp1=entry + risk * p["tp1_r"],
            tp2=entry + risk * p["tp2_r"],
            confidence=0.0,
            note="ema%d>ema%d, %d-bar high, rsi %.1f, atr %.2f%%"
                 % (p["ema_fast"], p["ema_slow"], p["breakout_lookback"],
                    momentum, atr_pct * 100),
        )
        if not draft.valid():
            return None

        score = 50.0
        score += min(15.0, max(0.0, (fast / slow - 1.0) * 2000.0))
        score += min(15.0, max(0.0, (entry / prior_high - 1.0) * 2000.0))
        if 55.0 <= momentum <= 70.0:
            score += 10.0
        if 0.002 <= atr_pct <= 0.02:
            score += 10.0
        draft.confidence = max(0.0, min(95.0, score))
        return draft

from __future__ import annotations

from typing import Optional

from ..indicators import atr, ema, rsi
from ..models import SignalDraft
from .base import CandleStrategy


class V4Scalp(CandleStrategy):
    """V4 liquidity-sweep momentum scalp (5m crypto, long or mirrored short).

    V1 trend breakouts lost money, V2 1h sweeps paid but were slow and V3 15m
    sweeps were marginal. V4 keeps the sweep-reclaim edge and adds the filters
    the earlier generations lacked: trend alignment, a volume expansion bar and
    a fee-aware minimum target so 10 bps fees plus 8 bps slippage cannot eat a
    thin TP1. Stops are 2 ATR (1 ATR stops were pure fee drag on 5m bars) and
    the ATR floor keeps the round-trip cost below ~0.5R.

    ``direction`` switches to the mirrored short: sweep above a 30-bar high,
    close back below it, EMA50 < EMA200 falling, RSI band mirrored to 45-60.
    """

    name = "v4_scalp"
    defaults = {
        "direction": "long",
        "ema_fast": 50,
        "ema_slow": 200,
        "ema_slope_bars": 5,
        "rsi_period": 14,
        "rsi_min": 40.0,
        "rsi_max": 55.0,
        "atr_period": 14,
        "sweep_lookback": 30,
        "reclaim_buffer": 0.0005,
        "vol_period": 20,
        "vol_mult": 1.5,
        "sl_atr": 2.0,
        "tp1_atr": 3.0,
        "tp2_atr": 4.5,
        "atr_pct_min": 0.004,
        "atr_pct_max": 0.012,
        "min_target_pct": 0.007,
        "require_ema_rising": True,
    }

    def warmup(self) -> int:
        p = self.params
        return max(p["ema_slow"] + p["ema_slope_bars"],
                   p["sweep_lookback"] + 1, p["rsi_period"] + 1,
                   p["atr_period"] + 1, p["vol_period"] + 1)

    def compute(self, candles) -> dict:
        p = self.params
        closes = [c.close for c in candles]
        volumes = [c.volume for c in candles]
        vol_sma = [None] * len(volumes)
        window = p["vol_period"]
        running = sum(volumes[:window])
        if len(volumes) >= window:
            vol_sma[window - 1] = running / window
            for idx in range(window, len(volumes)):
                running += volumes[idx] - volumes[idx - window]
                vol_sma[idx] = running / window
        return {
            "ema_fast": ema(closes, p["ema_fast"]),
            "ema_slow": ema(closes, p["ema_slow"]),
            "rsi": rsi(closes, p["rsi_period"]),
            "atr": atr(candles, p["atr_period"]),
            "vol_sma": vol_sma,
        }

    def evaluate(self, candles, index: int) -> Optional[SignalDraft]:
        p = self.params
        direction = str(p.get("direction") or "long").lower()
        if direction not in ("long", "short"):
            return None
        short = direction == "short"
        if index < self.warmup():
            return None
        ctx = self.context(candles)
        fast = ctx["ema_fast"][index]
        slow = ctx["ema_slow"][index]
        prev_slow = ctx["ema_slow"][index - p["ema_slope_bars"]]
        momentum = ctx["rsi"][index]
        volatility = ctx["atr"][index]
        vol_avg = ctx["vol_sma"][index]
        if None in (fast, slow, prev_slow, momentum, volatility, vol_avg):
            return None
        if vol_avg <= 0:
            return None

        candle = candles[index]
        entry = candle.close
        if entry <= 0:
            return None
        atr_pct = volatility / entry

        window = candles[index - p["sweep_lookback"]:index]
        if short:
            edge = max(c.high for c in window)
            swept = (candle.high > edge
                     and entry <= edge * (1.0 - p["reclaim_buffer"])
                     and entry < candle.open)
            band_min = 100.0 - p["rsi_max"]
            band_max = 100.0 - p["rsi_min"]
            aligned = entry < slow and fast < slow
            slope_ok = slow < prev_slow
        else:
            edge = min(c.low for c in window)
            swept = (candle.low < edge
                     and entry >= edge * (1.0 + p["reclaim_buffer"])
                     and entry > candle.open)
            band_min = p["rsi_min"]
            band_max = p["rsi_max"]
            aligned = entry > slow and fast > slow
            slope_ok = slow > prev_slow

        if not swept:
            return None
        if not (band_min <= momentum <= band_max):
            return None
        if candle.volume < vol_avg * p["vol_mult"]:
            return None
        if not (p["atr_pct_min"] <= atr_pct <= p["atr_pct_max"]):
            return None
        if not aligned:
            return None
        if p["require_ema_rising"] and not slope_ok:
            return None

        risk = volatility * p["sl_atr"]
        target1 = max(volatility * p["tp1_atr"], entry * p["min_target_pct"])
        target2 = max(volatility * p["tp2_atr"], target1 * 1.6)
        if short:
            sl = entry + risk
            tp1 = entry - target1
            tp2 = entry - target2
            trend_note = "ema%d<ema%d" % (p["ema_fast"], p["ema_slow"])
        else:
            sl = entry - risk
            tp1 = entry + target1
            tp2 = entry + target2
            trend_note = "ema%d>ema%d" % (p["ema_fast"], p["ema_slow"])
        draft = SignalDraft(
            entry=entry,
            sl=sl,
            tp1=tp1,
            tp2=tp2,
            confidence=0.0,
            note=("v4 %ssweep %d-bar %s, vol %.1fx, rsi %.1f, atr %.2f%%, "
                  "%s" % ("short " if short else "", p["sweep_lookback"],
                          "high" if short else "low", candle.volume / vol_avg,
                          momentum, atr_pct * 100, trend_note)),
            side=direction,
        )
        if not draft.valid():
            return None

        if short:
            trend_score = max(0.0, (1.0 - entry / slow) * 400.0)
            depth = (candle.high - edge) / entry
        else:
            trend_score = max(0.0, (entry / slow - 1.0) * 400.0)
            depth = (edge - candle.low) / entry
        score = 60.0
        score += min(8.0, trend_score)
        score += min(8.0, max(0.0, (candle.volume / vol_avg - 1.0) * 4.0))
        score += min(7.0, max(0.0, depth * 6000.0))
        if band_min <= momentum <= band_max:
            score += 5.0
        draft.confidence = max(60.0, min(95.0, score))
        return draft

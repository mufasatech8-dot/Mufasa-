import math
import unittest
from unittest import mock

from signal_engine.engine import scan_configured
from signal_engine.models import Candle
from signal_engine.strategies import build_strategy
from signal_engine.strategies.base import CandleStrategy
from signal_engine.strategies.orb import OpeningRangeBreakout
from signal_engine.strategies.session_breakout import SessionBreakout
from signal_engine.strategies.sweep_reversal import SweepReversal
from signal_engine.strategies.trend_breakout import TrendBreakout
from signal_engine.strategies.v4_scalp import V4Scalp
from tests.helpers import et_ms, make_series, utc_ms


class _CountingStrategy(CandleStrategy):
    def __init__(self):
        super().__init__()
        self.calls = 0

    def compute(self, candles) -> dict:
        self.calls += 1
        return {"last": candles[-1].close}


class ContextCacheTests(unittest.TestCase):
    def test_unchanged_series_reuses_the_cache(self):
        candles = make_series([100 + index * 0.1 for index in range(40)])
        strategy = _CountingStrategy()
        first = strategy.context(candles)
        second = strategy.context(candles)
        self.assertIs(first, second)
        self.assertEqual(strategy.calls, 1)

    def test_changed_content_recomputes_even_with_same_id_len_and_timestamps(self):
        # scan() rebinds a fresh candles[:-1] slice per symbol, so CPython hands
        # the next symbol the freed list's address: id(), len() and both
        # timestamps match. The key must still notice different prices.
        candles = make_series([100 + index * 0.1 for index in range(40)])
        strategy = _CountingStrategy()
        first = strategy.context(candles)
        middle = len(candles) // 2
        original = candles[middle]
        candles[middle] = Candle(
            ts=original.ts, open=original.open, high=original.high + 3.0,
            low=original.low, close=original.close + 3.0, volume=original.volume,
        )
        second = strategy.context(candles)
        self.assertIsNot(first, second)
        self.assertEqual(strategy.calls, 2)


class TrendBreakoutTests(unittest.TestCase):
    def _uptrend(self):
        prices = [100 + index * 0.12 + 0.8 * math.sin(index / 3.0)
                  for index in range(120)]
        prices[-1] = max(prices[-21:-1]) + 1.5
        return make_series(prices, interval="15m", spread=0.5)

    def test_breakout_generates_a_valid_long(self):
        candles = self._uptrend()
        strategy = TrendBreakout({"rsi_min": 0, "rsi_max": 100})
        draft = strategy.evaluate(candles, len(candles) - 1)
        self.assertIsNotNone(draft)
        self.assertLess(draft.sl, draft.entry)
        self.assertGreater(draft.tp1, draft.entry)
        self.assertGreaterEqual(draft.tp2, draft.tp1)
        self.assertGreater(draft.confidence, 0)
        self.assertIsNone(draft.session_key)

    def test_downtrend_has_no_signal(self):
        prices = [120 - index * 0.5 for index in range(120)]
        candles = make_series(prices, interval="15m")
        strategy = TrendBreakout()
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_confidence_filter_can_reject(self):
        candles = self._uptrend()
        strategy = TrendBreakout({"rsi_min": 0, "rsi_max": 100,
                                  "atr_pct_min": 0.5})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))


class SessionBreakoutTests(unittest.TestCase):
    def _asian_range_day(self):
        # Drift inside the range so its width is several ATRs, like a real
        # 7-hour range (EURUSD is typically 5-8x its 15-minute ATR).
        start = utc_ms(2026, 11, 5, 0, 0)
        prices = [99.0 + index * 0.08 for index in range(28)] + [100.5, 102.0]
        return make_series(prices, start_ts=start, interval="15m", spread=0.1)

    def test_breakout_after_asian_range(self):
        candles = self._asian_range_day()
        strategy = SessionBreakout()
        draft = strategy.evaluate(candles, len(candles) - 1)
        self.assertIsNotNone(draft)
        self.assertAlmostEqual(draft.sl, 98.9)
        self.assertAlmostEqual(draft.entry, 102.0)
        self.assertEqual(draft.session_key, "2026-11-05")

    def test_no_signal_before_breakout(self):
        candles = self._asian_range_day()
        strategy = SessionBreakout()
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 2))

    def test_range_width_filter_rejects_tight_range(self):
        candles = self._asian_range_day()
        strategy = SessionBreakout({"min_range_atr": 20.0})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))


class OpeningRangeBreakoutTests(unittest.TestCase):
    def _session(self):
        start = et_ms(2026, 11, 5, 9, 30)
        prices = [100.0, 100.0, 100.0, 100.0, 100.0, 102.0]
        return make_series(prices, start_ts=start, interval="5m", spread=1.0)

    def test_breakout_above_opening_range(self):
        candles = self._session()
        strategy = OpeningRangeBreakout()
        draft = strategy.evaluate(candles, 5)
        self.assertIsNotNone(draft)
        self.assertAlmostEqual(draft.sl, 100.0)
        self.assertAlmostEqual(draft.entry, 102.0)
        self.assertEqual(draft.session_key, "2026-11-05")

    def test_range_forming_has_no_signal(self):
        candles = self._session()
        strategy = OpeningRangeBreakout()
        self.assertIsNone(strategy.evaluate(candles, 2))


class SweepReversalTests(unittest.TestCase):
    def _sweep_series(self):
        # Long uptrend (price far above the 200-EMA), then a 10-bar washout
        # that undercuts the prior 20-bar low before closing back above it.
        prices = [80 + index * 0.2 for index in range(210)]
        prices += [119.0, 118.0, 116.5, 115.0, 113.5, 112.5, 111.8, 111.2,
                   112.0]
        candles = make_series(prices, interval="1h", spread=0.5)
        prior_low = min(c.low for c in candles[-21:-1])
        last = candles[-1]
        candles[-1] = Candle(
            ts=last.ts, open=last.open, high=last.close + 0.4,
            low=prior_low - 0.4, close=last.close, volume=last.volume)
        return candles

    def test_sweep_above_trend_ema_opens_a_long(self):
        candles = self._sweep_series()
        strategy = SweepReversal()
        draft = strategy.evaluate(candles, len(candles) - 1)
        self.assertIsNotNone(draft)
        risk = draft.entry - draft.sl
        self.assertAlmostEqual(draft.tp1 - draft.entry, risk * 1.5)
        self.assertGreater(draft.tp2, draft.tp1)
        self.assertGreater(draft.confidence, 55.0)
        self.assertLessEqual(draft.confidence, 95.0)

    def test_no_sweep_means_no_signal(self):
        candles = make_series(
            [80 + index * 0.2 for index in range(220)], interval="1h")
        strategy = SweepReversal()
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_hot_rsi_is_rejected(self):
        prices = [80 + index * 0.2 for index in range(220)]
        candles = make_series(prices, interval="1h", spread=0.5)
        prior_low = min(c.low for c in candles[-21:-1])
        last = candles[-1]
        candles[-1] = Candle(
            ts=last.ts, open=last.open, high=last.close + 0.4,
            low=prior_low - 0.4, close=last.close, volume=last.volume)
        strategy = SweepReversal()
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_below_trend_ema_is_rejected(self):
        prices = [140 - index * 0.2 for index in range(219)] + [97.0]
        candles = make_series(prices, interval="1h", spread=0.5)
        prior_low = min(c.low for c in candles[-21:-1])
        last = candles[-1]
        candles[-1] = Candle(
            ts=last.ts, open=last.open, high=last.close + 0.4,
            low=prior_low - 0.4, close=last.close, volume=last.volume)
        strategy = SweepReversal()
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_volatility_band_can_reject(self):
        candles = self._sweep_series()
        strategy = SweepReversal({"atr_pct_max": 0.005})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_warmup_needs_the_full_trend_ema(self):
        candles = make_series(
            [100 + index * 0.1 for index in range(150)], interval="1h")
        strategy = SweepReversal()
        self.assertEqual(strategy.warmup(), 200)
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_registry_builds_the_strategy_by_name(self):
        strategy = build_strategy("crypto", "sweep_reversal",
                                  {"rsi_max": 40.0})
        self.assertIsInstance(strategy, SweepReversal)
        self.assertEqual(strategy.name, "sweep_reversal")
        self.assertEqual(strategy.params["rsi_max"], 40.0)


class V4ScalpTests(unittest.TestCase):
    def _series(self, volumes=None, last_low_extra=0.6):
        # 205 bars of grind-up (ema50 > ema200, ema200 rising), then a
        # pullback whose last bar undercuts the prior 30-bar low and closes
        # back above it on a volume spike.
        prices = [100 + index * 0.08 for index in range(205)]
        prices += [116.3, 116.0, 115.4, 114.8, 114.2, 113.8, 113.5, 113.9]
        volumes = volumes or [1000.0] * (len(prices) - 1) + [4000.0]
        candles = []
        for index, price in enumerate(prices):
            previous = prices[index - 1] if index else price
            low = min(previous, price) - 0.5
            if index == len(prices) - 1:
                low = previous - last_low_extra
            candles.append(Candle(
                ts=1762344000000 + index * 300000, open=previous,
                high=max(previous, price) + 0.5, low=low, close=price,
                volume=volumes[index]))
        return candles

    def test_sweep_with_volume_opens_a_fee_aware_long(self):
        candles = self._series()
        strategy = V4Scalp({"rsi_min": 0, "rsi_max": 100})
        draft = strategy.evaluate(candles, len(candles) - 1)
        self.assertIsNotNone(draft)
        risk = draft.entry - draft.sl
        self.assertAlmostEqual(draft.tp1 - draft.entry, risk * 1.5)
        self.assertGreaterEqual(draft.tp2, draft.tp1)
        self.assertGreaterEqual(draft.confidence, 60.0)
        self.assertIn("v4", draft.note)

    def test_default_rsi_band_rejects_a_deep_sweep(self):
        candles = self._series()
        strategy = V4Scalp()
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_no_sweep_means_no_signal(self):
        candles = make_series(
            [100 + index * 0.08 for index in range(220)], interval="5m")
        strategy = V4Scalp({"rsi_min": 0, "rsi_max": 100})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_volume_expansion_is_required(self):
        volumes = [1000.0] * 212 + [1000.0]
        candles = self._series(volumes=volumes)
        strategy = V4Scalp({"rsi_min": 0, "rsi_max": 100})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_below_the_trend_ema_is_rejected(self):
        prices = [140 - index * 0.1 for index in range(219)] + [117.5]
        candles = make_series(prices, interval="5m")
        prior_low = min(c.low for c in candles[-31:-1])
        last = candles[-1]
        candles[-1] = Candle(
            ts=last.ts, open=last.close, high=last.close + 1.0,
            low=prior_low - 0.4, close=last.close + 0.7, volume=4000.0)
        strategy = V4Scalp({"rsi_min": 0, "rsi_max": 100})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_volatility_band_can_reject(self):
        candles = self._series()
        strategy = V4Scalp({"rsi_min": 0, "rsi_max": 100,
                            "atr_pct_max": 0.001})
        self.assertIsNone(strategy.evaluate(candles, len(candles) - 1))

    def test_registry_builds_v4_by_name(self):
        strategy = build_strategy("crypto", "v4_scalp", {"sl_atr": 2.5})
        self.assertIsInstance(strategy, V4Scalp)
        self.assertEqual(strategy.name, "v4_scalp")
        self.assertEqual(strategy.params["sl_atr"], 2.5)

    def test_short_direction_mirrors_the_sweep(self):
        candles = self._series()
        pivot = 116.0
        mirrored = [Candle(ts=c.ts, open=2 * pivot - c.open,
                           high=2 * pivot - c.low, low=2 * pivot - c.high,
                           close=2 * pivot - c.close, volume=c.volume)
                    for c in candles]
        strategy = V4Scalp({"direction": "short", "rsi_min": 0,
                            "rsi_max": 100})
        draft = strategy.evaluate(mirrored, len(mirrored) - 1)
        self.assertIsNotNone(draft)
        self.assertEqual(draft.side, "short")
        self.assertGreater(draft.sl, draft.entry)
        self.assertLess(draft.tp1, draft.entry)
        self.assertLessEqual(draft.tp2, draft.tp1)
        risk = draft.sl - draft.entry
        self.assertAlmostEqual(draft.entry - draft.tp1, risk * 1.5)
        self.assertIn("short", draft.note)

    def test_long_direction_is_the_default(self):
        candles = self._series()
        strategy = V4Scalp({"rsi_min": 0, "rsi_max": 100})
        draft = strategy.evaluate(candles, len(candles) - 1)
        self.assertIsNotNone(draft)
        self.assertEqual(draft.side, "long")


class ScanConfiguredStrategyTests(unittest.TestCase):
    def test_market_strategy_key_reaches_scan(self):
        cfg = {
            "scan": {"markets": {"forex": {
                "symbols": ["EURUSD"], "timeframe": "1h",
                "strategy": "sweep_reversal", "candles": 400,
            }}},
            "cache_dir": "/tmp/unused",
        }
        captured = {}

        def fake_scan(market, symbols, timeframe, **kwargs):
            captured.update(kwargs)
            captured["market"] = market
            captured["timeframe"] = timeframe
            captured["symbols"] = symbols
            return []

        with mock.patch("signal_engine.engine.scan", side_effect=fake_scan):
            scan_configured(cfg, offline=True, write=False)
        self.assertEqual(captured["strategy_name"], "sweep_reversal")
        self.assertEqual(captured["timeframe"], "1h")
        self.assertEqual(captured["limit"], 400)
        self.assertEqual(captured["symbols"], ["EURUSD"])

    def test_missing_strategy_key_falls_back_to_market_default(self):
        cfg = {
            "scan": {"markets": {"forex": {
                "symbols": ["EURUSD"], "timeframe": "1h",
            }}},
            "cache_dir": "/tmp/unused",
        }
        captured = {}

        def fake_scan(market, symbols, timeframe, **kwargs):
            captured.update(kwargs)
            return []

        with mock.patch("signal_engine.engine.scan", side_effect=fake_scan):
            scan_configured(cfg, offline=True, write=False)
        self.assertIsNone(captured["strategy_name"])


if __name__ == "__main__":
    unittest.main()

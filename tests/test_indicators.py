import unittest

from signal_engine.indicators import atr, average, ema, highest, lowest, rsi
from tests.helpers import make_series


class IndicatorTests(unittest.TestCase):
    def test_ema_seed_and_step(self):
        values = ema([1, 2, 3, 4, 5], 3)
        self.assertEqual(values[:2], [None, None])
        self.assertAlmostEqual(values[2], 2.0)
        self.assertAlmostEqual(values[3], 3.0)
        self.assertAlmostEqual(values[4], 4.0)

    def test_ema_needs_warmup(self):
        self.assertEqual(ema([1, 2], 3), [None, None])

    def test_rsi_of_monotonic_rise_is_100(self):
        values = list(range(1, 20))
        result = rsi(values, 14)
        self.assertIsNone(result[13])
        self.assertAlmostEqual(result[-1], 100.0)

    def test_rsi_of_monotonic_fall_is_0(self):
        values = list(range(20, 1, -1))
        result = rsi(values, 14)
        self.assertAlmostEqual(result[-1], 0.0)

    def test_atr_constant_range(self):
        candles = make_series([100.0] * 20, spread=1.0, interval="5m")
        values = atr(candles, 14)
        self.assertIsNone(values[13])
        self.assertAlmostEqual(values[14], 2.0)

    def test_rolling_helpers(self):
        self.assertEqual(highest([1, 5, 3, 9, 2], 1, 4), 9)
        self.assertEqual(lowest([1, 5, 3, 9, 2], 1, 4), 3)
        self.assertIsNone(highest([], 0, 0))
        self.assertAlmostEqual(average([2, 4, 6]), 4.0)


if __name__ == "__main__":
    unittest.main()

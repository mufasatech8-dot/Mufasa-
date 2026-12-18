import math
import os
import tempfile
import time
import unittest

from signal_engine.config import load_config
from signal_engine.data.base import DataError
from signal_engine.data.cache import cache_path, write_cache
from signal_engine.engine import scan
from signal_engine.store import list_signals
from tests.helpers import make_series


class RecentScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        step = 15 * 60 * 1000
        start = int(time.time() * 1000) // step * step - 119 * step
        self.start = start
        prices = [100 + index * 0.12 + 0.8 * math.sin(index / 3.0)
                  for index in range(120)]
        jump = max(prices[-22:-3]) + 1.5
        prices[-3] = jump
        prices[-2] = jump + 0.1
        prices[-1] = jump + 0.2
        candles = make_series(prices, start_ts=start, interval="15m", spread=0.5)
        write_cache(cache_path(self.tmp.name, "crypto", "TESTUSDT", "15m"),
                    "crypto", "TESTUSDT", "15m", candles)

        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["cache_dir"] = self.tmp.name
        self.cfg["min_confidence"] = 0.0
        self.cfg["scan"]["max_age_minutes"] = 0
        self.cfg["strategy_params"] = {
            "rsi_min": 0.0, "rsi_max": 100.0, "atr_pct_min": 0.0,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def _scan(self, lookback):
        return scan("crypto", ["TESTUSDT"], "15m", limit=200,
                    offline=True, config=self.cfg, lookback_bars=lookback)

    def test_breakout_between_scans_is_found_by_lookback(self):
        self.assertEqual(self._scan(1), [])
        signals = self._scan(5)
        self.assertEqual(len(signals), 1)
        signal = signals[0]
        self.assertEqual(signal["symbol"], "TESTUSDT")
        self.assertTrue(signal["new"])
        self.assertLess(signal["sl"], signal["entry"])
        self.assertGreater(signal["tp1"], signal["entry"])

    def test_same_session_is_not_stored_twice(self):
        self.assertEqual(len(self._scan(5)), 1)
        self.assertEqual(self._scan(5), [])

    def test_stale_candles_are_not_delivered(self):
        self.cfg["scan"]["max_age_minutes"] = 1
        self.assertEqual(self._scan(5), [])

    def test_no_write_keeps_database_empty(self):
        signals = scan("crypto", ["TESTUSDT"], "15m", limit=200,
                       offline=True, write=False, config=self.cfg,
                       lookback_bars=5)
        self.assertEqual(len(signals), 1)
        self.assertFalse(signals[0]["new"])
        self.assertEqual(list_signals(self.cfg["db_path"]), [])

    def test_bad_symbol_does_not_block_the_rest(self):
        signals = scan("crypto", ["MISSINGUSDT", "TESTUSDT"], "15m", limit=200,
                       offline=True, config=self.cfg, lookback_bars=5)
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["symbol"], "TESTUSDT")

    def test_each_coin_is_scanned_independently(self):
        # A different price scale proves the second symbol is not evaluated
        # with the first symbol's indicators; the old id()-keyed cache did
        # exactly that because scan() reuses the freed candles[:-1] address.
        prices = [1.0 + index * 0.0012 + 0.004 * math.sin(index / 3.0)
                  for index in range(120)]
        prices[-2] = max(prices[-21:-1]) + 0.02
        prices[-1] = prices[-2] + 0.002
        candles = make_series(prices, start_ts=self.start, interval="15m",
                              spread=0.01)
        write_cache(cache_path(self.tmp.name, "crypto", "TEST2USDT", "15m"),
                    "crypto", "TEST2USDT", "15m", candles)
        signals = scan("crypto", ["TESTUSDT", "TEST2USDT"], "15m", limit=200,
                       offline=True, config=self.cfg, lookback_bars=5)
        self.assertEqual(sorted(row["symbol"] for row in signals),
                         ["TEST2USDT", "TESTUSDT"])
        entries = {row["symbol"]: row["entry"] for row in signals}
        self.assertLess(entries["TEST2USDT"], 5.0)

    def test_all_symbols_failing_still_raises(self):
        with self.assertRaises(DataError):
            scan("crypto", ["MISSINGUSDT"], "15m", limit=200,
                 offline=True, config=self.cfg, lookback_bars=5)


if __name__ == "__main__":
    unittest.main()

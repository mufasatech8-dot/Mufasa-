import os
import tempfile
import unittest
from unittest import mock

from signal_engine.data.base import DataError
from signal_engine.data.binance import BinanceAdapter
from signal_engine.data.cache import cache_path, read_cache, write_cache
from signal_engine.data.registry import load_candles
from signal_engine.data.yahoo import YahooAdapter
from tests.helpers import make_series


class SymbolTests(unittest.TestCase):
    def test_binance_symbols(self):
        self.assertEqual(BinanceAdapter.normalize("BTC-USD"), "BTCUSDT")
        self.assertEqual(BinanceAdapter.normalize("ETH/USDT"), "ETHUSDT")
        self.assertEqual(BinanceAdapter.normalize("SOLUSD"), "SOLUSDT")

    def test_yahoo_symbols(self):
        self.assertEqual(YahooAdapter("forex").normalize("EURUSD"), "EURUSD=X")
        self.assertEqual(YahooAdapter("forex").normalize("eur/usd"), "EURUSD=X")
        self.assertEqual(YahooAdapter("stocks").normalize("BRK.B"), "BRK-B")

    def test_yahoo_ranges(self):
        self.assertEqual(YahooAdapter._range_for("15m", 500), "1mo")
        self.assertEqual(YahooAdapter._range_for("1d", 400), "2y")


class BinanceFuturesFallbackTests(unittest.TestCase):
    ROW = [1700000000000, "1.0", "1.2", "0.9", "1.1", "100"]

    def test_spot_symbol_never_hits_futures(self):
        calls = []

        def fake(url, **kwargs):
            calls.append(url)
            return [self.ROW]

        with mock.patch("signal_engine.data.binance.http_json", fake):
            candles = BinanceAdapter().fetch("BTCUSDT", "15m", 10)
        self.assertEqual(len(candles), 1)
        self.assertTrue(all("/api/v3/" in url for url in calls))

    def test_futures_only_symbol_falls_back(self):
        calls = []

        def fake(url, **kwargs):
            calls.append(url)
            if "/api/v3/" in url:
                raise DataError("Invalid symbol.")
            return [self.ROW]

        with mock.patch("signal_engine.data.binance.http_json", fake):
            candles = BinanceAdapter().fetch("RIVERUSDT", "15m", 10)
        self.assertEqual(len(candles), 1)
        self.assertAlmostEqual(candles[0].close, 1.1)
        self.assertTrue(any("fapi.binance.com" in url for url in calls))


class CacheTests(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = cache_path(tmp, "crypto", "BTCUSDT", "15m")
            candles = make_series([100, 101, 102], interval="15m")
            write_cache(path, "crypto", "BTCUSDT", "15m", candles)
            loaded = read_cache(path)
            self.assertEqual(len(loaded), 3)
            self.assertEqual(loaded[-1].close, 102.0)

    def test_offline_uses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = cache_path(tmp, "crypto", "BTCUSDT", "15m")
            write_cache(path, "crypto", "BTCUSDT", "15m",
                        make_series([100, 101], interval="15m"))
            candles, source = load_candles("crypto", "BTC-USD", "15m", 10,
                                           tmp, offline=True)
            self.assertEqual(len(candles), 2)
            self.assertIn("offline", source)

    def test_offline_without_cache_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(DataError):
                load_candles("crypto", "BTCUSDT", "15m", 10, tmp, offline=True)


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest

from signal_engine.extras import equities


def product(symbol, tags):
    return {"s": symbol, "tags": tags}


class EquityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = {"cache_dir": self.tmp.name}
        equities._MEM.clear()

    def tearDown(self):
        equities._MEM.clear()
        self.tmp.cleanup()

    def test_parse_products_keeps_only_bstocks(self):
        doc = {"data": [
            product("AMATBUSDT", ["bStocks", "newListing"]),
            product("KITEUSDT", ["Seed", "AI"]),
            product("APPBUSDT", ["bStocks"]),
            {"s": "NOPEUSDT"},
        ]}
        self.assertEqual(equities.parse_products(doc),
                         {"AMATBUSDT", "APPBUSDT"})

    def test_fetch_is_cached_for_later_calls(self):
        calls = []

        def fetch():
            calls.append(1)
            return {"data": [product("AMATBUSDT", ["bStocks"])]}

        symbols, source = equities.equity_symbols(self.cfg, fetcher=fetch)
        self.assertEqual(symbols, {"AMATBUSDT"})
        self.assertEqual(source, "fetch")
        self.assertTrue(os.path.exists(
            os.path.join(self.tmp.name, "bstocks.json")))

        symbols, source = equities.equity_symbols(
            self.cfg, fetcher=lambda: (_ for _ in ()).throw(RuntimeError()))
        self.assertEqual(symbols, {"AMATBUSDT"})
        self.assertEqual(len(calls), 1)

    def test_stale_cache_survives_a_failed_refresh(self):
        equities.equity_symbols(
            self.cfg, fetcher=lambda: {"data": [
                product("AMATBUSDT", ["bStocks"])]},
            now=1_000_000)
        equities._MEM.clear()
        symbols, source = equities.equity_symbols(
            self.cfg, fetcher=lambda: (_ for _ in ()).throw(RuntimeError()),
            now=1_000_000 + 7 * 3600)
        self.assertEqual(symbols, {"AMATBUSDT"})
        self.assertEqual(source, "stale")

    def test_missing_feed_returns_empty_until_retry(self):
        calls = []

        def failing():
            calls.append(1)
            raise RuntimeError("offline")

        symbols, source = equities.equity_symbols(self.cfg, fetcher=failing,
                                                  now=2_000_000)
        self.assertEqual(symbols, set())
        self.assertEqual(source, "none")
        symbols, source = equities.equity_symbols(self.cfg, fetcher=failing,
                                                  now=2_000_000 + 60)
        self.assertEqual(source, "none")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()

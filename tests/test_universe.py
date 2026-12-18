import json
import os
import tempfile
import time
import unittest
from unittest import mock

from signal_engine.data.base import DataError
from signal_engine.universe import (load_universe, parse_exchange_info,
                                    resolve_crypto_symbols)

NOW_MS = 1_800_000_000_000


def item(symbol, base, quote="USDT", status="TRADING", onboard=None, spot=True):
    row = {"symbol": symbol, "baseAsset": base, "quoteAsset": quote,
           "status": status, "isSpotTradingAllowed": spot}
    if onboard is not None:
        row["onboardDate"] = onboard
    return row


class UniverseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_parse_filters_stables_fiat_and_non_spot(self):
        doc = {"symbols": [
            item("BTCUSDT", "BTC", onboard=NOW_MS - 5 * 86_400_000),
            item("PEPEUSDT", "PEPE", onboard=NOW_MS - 900 * 86_400_000),
            item("USDCUSDT", "USDC"),
            item("EURUSDT", "EUR"),
            item("ETHBTC", "ETH", quote="BTC"),
            item("OLDUSDT", "OLD", status="BREAK"),
            item("NOPEUSDT", "NOPE", spot=False),
        ]}
        parsed = parse_exchange_info(doc, now_ms=NOW_MS)
        symbols = [row["symbol"] for row in parsed["symbols"]]
        self.assertEqual(symbols, ["BTCUSDT", "PEPEUSDT"])
        fresh = {row["symbol"]: row["new_listing"] for row in parsed["symbols"]}
        self.assertTrue(fresh["BTCUSDT"])
        self.assertFalse(fresh["PEPEUSDT"])
        self.assertEqual(parsed["new_count"], 1)

    def test_resolve_merges_config_extras_and_skips_excludes(self):
        cached = {
            "at": int(time.time()),
            "source": "binance",
            "symbols": [
                {"symbol": "BTCUSDT", "base": "BTC", "new_listing": False},
                {"symbol": "WIFUSDT", "base": "WIF", "new_listing": True},
                {"symbol": "BADUSDT", "base": "BAD", "new_listing": False},
            ],
        }
        with open(os.path.join(self.tmp.name, "universe.json"), "w") as fh:
            json.dump(cached, fh)
        symbols, meta, doc = resolve_crypto_symbols({
            "all_symbols": True,
            "symbols": ["ETHUSDT"],
            "exclude": ["BADUSDT"],
        }, self.tmp.name)
        self.assertEqual(symbols, ["ETHUSDT", "BTCUSDT", "WIFUSDT"])
        self.assertTrue(meta["WIFUSDT"]["new_listing"])
        self.assertEqual(doc["source"], "binance")

    def test_max_symbols_caps_the_list(self):
        cached = {
            "at": int(time.time()), "source": "binance",
            "symbols": [{"symbol": "A%dUSDT" % i, "base": "A%d" % i,
                         "new_listing": False} for i in range(10)],
        }
        with open(os.path.join(self.tmp.name, "universe.json"), "w") as fh:
            json.dump(cached, fh)
        symbols, _, _ = resolve_crypto_symbols(
            {"all_symbols": True, "symbols": [], "max_symbols": 4},
            self.tmp.name)
        self.assertEqual(len(symbols), 4)

    def test_offline_uses_cache_without_network(self):
        cached = {"at": 1, "source": "binance", "symbols": [
            {"symbol": "BTCUSDT", "base": "BTC", "new_listing": False}]}
        with open(os.path.join(self.tmp.name, "universe.json"), "w") as fh:
            json.dump(cached, fh)
        with mock.patch("signal_engine.universe.http_json") as http:
            doc = load_universe(self.tmp.name, offline=True)
        http.assert_not_called()
        self.assertTrue(doc["cached"])
        self.assertEqual(doc["count"], 1)

    def test_network_failure_falls_back_to_stale_cache(self):
        cached = {"at": 1, "source": "binance", "symbols": [
            {"symbol": "ETHUSDT", "base": "ETH", "new_listing": False}]}
        with open(os.path.join(self.tmp.name, "universe.json"), "w") as fh:
            json.dump(cached, fh)
        with mock.patch("signal_engine.universe.http_json",
                        side_effect=DataError("offline")):
            doc = load_universe(self.tmp.name, ttl=0)
        self.assertTrue(doc.get("stale"))
        self.assertEqual(doc["symbols"][0]["symbol"], "ETHUSDT")

    def test_first_run_seeds_and_later_listings_are_flagged_new(self):
        first = {"symbols": [item("BTCUSDT", "BTC"), item("WIFUSDT", "WIF")]}
        second = {"symbols": [item("BTCUSDT", "BTC"), item("WIFUSDT", "WIF"),
                              item("NEWUSDT", "NEW")]}
        with mock.patch("signal_engine.universe.http_json", return_value=first):
            doc = load_universe(self.tmp.name, refresh=True)
        self.assertEqual(doc["new_count"], 0)
        with mock.patch("signal_engine.universe.http_json", return_value=second):
            doc = load_universe(self.tmp.name, refresh=True)
        flags = {row["symbol"]: row["new_listing"] for row in doc["symbols"]}
        self.assertTrue(flags["NEWUSDT"])
        self.assertFalse(flags["BTCUSDT"])
        self.assertEqual(doc["new_count"], 1)

    def test_without_all_symbols_only_config_coins_are_used(self):
        symbols, meta, doc = resolve_crypto_symbols(
            {"all_symbols": False, "symbols": ["btcusdt", "BTC-USDT"]},
            self.tmp.name)
        self.assertEqual(symbols, ["BTCUSDT"])
        self.assertIsNone(doc)
        self.assertIn("BTCUSDT", meta)


if __name__ == "__main__":
    unittest.main()

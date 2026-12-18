import os
import tempfile
import unittest
from unittest import mock

from signal_engine.config import load_config
from signal_engine.extras import binance, trading
from signal_engine.extras.sizing import TradeError
from signal_engine.store import save_signal

EXCHANGE_INFO = {
    "symbols": [{
        "symbol": "BTCUSDT",
        "status": "TRADING",
        "baseAsset": "BTC",
        "quoteAsset": "USDT",
        "filters": [
            {"filterType": "LOT_SIZE", "stepSize": "0.00001000",
             "minQty": "0.00001000", "maxQty": "9000.00000000"},
            {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.00001000",
             "minQty": "0.00001000"},
            {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
            {"filterType": "NOTIONAL", "minNotional": "5.00000000"},
        ],
    }]
}


def signal(symbol="BTCUSDT", entry=100000.0, sl=95000.0, tp=110000.0):
    return {
        "id": "b1n4nc3b1n4n", "symbol": symbol, "market": "crypto",
        "entry": entry, "sl": sl, "tp1": tp, "tp2": tp * 1.05,
        "side": "long", "status": "active", "timeframe": "15m",
        "strategy": "trend_breakout", "rr": 2.0, "confidence": 70.0,
        "created_at": "2026-11-08T10:00:00Z",
    }


class FilterTests(unittest.TestCase):
    def setUp(self):
        binance._FILTERS.clear()

    def tearDown(self):
        binance._FILTERS.clear()

    def test_qty_is_floored_to_exchange_step(self):
        with mock.patch.object(binance, "_request", return_value=EXCHANGE_INFO):
            checked = binance.check_qty("BTCUSDT", 0.00015999, 100000.0)
        self.assertAlmostEqual(checked["qty"], 0.00015)
        self.assertAlmostEqual(checked["notional"], 15.0)

    def test_min_notional_is_enforced(self):
        with mock.patch.object(binance, "_request", return_value=EXCHANGE_INFO):
            with self.assertRaises(TradeError):
                binance.check_qty("BTCUSDT", 0.00001, 100000.0)

    def test_market_order_params(self):
        with mock.patch.object(binance, "_request", return_value=EXCHANGE_INFO):
            order = binance.build_order("btcusdt", 0.00015999, "buy")
        self.assertEqual(order["symbol"], "BTCUSDT")
        self.assertEqual(order["side"], "BUY")
        self.assertEqual(order["type"], "MARKET")
        self.assertEqual(order["quantity"], "0.00015")

    def test_protection_uses_tick_size(self):
        with mock.patch.object(binance, "_request", return_value=EXCHANGE_INFO):
            oco = binance.build_protection("BTCUSDT", 0.00015, 95000.0, 110000.0)
        self.assertEqual(oco["side"], "SELL")
        self.assertEqual(oco["stopPrice"], "95000")
        self.assertEqual(oco["price"], "110000")
        self.assertEqual(oco["stopLimitPrice"], "94525")

    def test_bad_target_is_rejected(self):
        with mock.patch.object(binance, "_request", return_value=EXCHANGE_INFO):
            with self.assertRaises(TradeError):
                binance.build_protection("BTCUSDT", 0.00015, 95000.0, 90000.0)

    def test_zero_market_lot_size_falls_back_to_lot_size(self):
        payload = {"symbols": [{
            "symbol": "BTCUSDT", "status": "TRADING",
            "baseAsset": "BTC", "quoteAsset": "USDT",
            "filters": [
                {"filterType": "LOT_SIZE", "stepSize": "0.00001000",
                 "minQty": "0.00001000", "maxQty": "9000.00000000"},
                {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.00000000",
                 "minQty": "0.00000000"},
            ]}]}
        with mock.patch.object(binance, "_request", return_value=payload):
            info = binance.exchange_symbol("BTCUSDT")
        self.assertAlmostEqual(info["step"], 0.00001)
        self.assertAlmostEqual(info["min_qty"], 0.00001)


class SubmitTests(unittest.TestCase):
    def setUp(self):
        binance._FILTERS.clear()
        self.calls = []

    def tearDown(self):
        binance._FILTERS.clear()

    def _fake(self, oco_fails=False):
        def fake(method, path, params=None, testnet=False, signed=False,
                 timeout=25):
            self.calls.append((method, path, dict(params or {}), testnet,
                               signed))
            if path == "/api/v3/exchangeInfo":
                return EXCHANGE_INFO
            if path == "/api/v3/order":
                return {"orderId": 42, "status": "FILLED",
                        "executedQty": "0.00015", "cummulativeQuoteQty": "15.00"}
            if path == "/api/v3/order/oco":
                if oco_fails:
                    raise binance.BinanceError("Binance 400: filter failure")
                return {"orderListId": 7, "listStatusType": "EXEC_STARTED"}
            raise AssertionError("unexpected path %s" % path)
        return fake

    def test_submit_attaches_oco_on_the_filled_qty(self):
        with mock.patch.object(binance, "_request", self._fake()):
            result = binance.submit(signal(), 0.00015, testnet=True)
        self.assertEqual(result["broker"], "binance-testnet")
        paths = [call[1] for call in self.calls]
        self.assertEqual(paths, ["/api/v3/exchangeInfo", "/api/v3/order",
                                 "/api/v3/order/oco"])
        oco = [call for call in self.calls if call[1] == "/api/v3/order/oco"][0]
        self.assertEqual(oco[2]["quantity"], "0.00015")
        self.assertTrue(oco[4])
        self.assertTrue(oco[3])
        self.assertIn("protection", result)

    def test_failed_protection_does_not_hide_the_fill(self):
        with mock.patch.object(binance, "_request", self._fake(oco_fails=True)):
            result = binance.submit(signal(), 0.00015, testnet=True)
        self.assertEqual(result["order"]["orderId"], 42)
        self.assertNotIn("protection", result)
        self.assertIn("filter failure", result["protection_error"])

    def test_unfilled_order_skips_protection(self):
        def fake(method, path, params=None, testnet=False, signed=False,
                 timeout=25):
            self.calls.append((method, path, dict(params or {}), testnet,
                               signed))
            if path == "/api/v3/exchangeInfo":
                return EXCHANGE_INFO
            return {"orderId": 43, "status": "NEW", "executedQty": "0.00000000"}
        with mock.patch.object(binance, "_request", fake):
            result = binance.submit(signal(), 0.00015, testnet=True)
        self.assertNotIn("protection", result)
        self.assertEqual([call[1] for call in self.calls],
                         ["/api/v3/exchangeInfo", "/api/v3/order"])


class BinanceGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["trading"] = {"db_path": os.path.join(self.tmp.name, "paper.db"),
                               "budget": 1000.0, "allow_live": False}
        self.row = signal()
        save_signal(self.cfg["db_path"], self.row)

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_mode_needs_env_flag(self):
        with mock.patch.dict(os.environ, {
                "BINANCE_API_KEY": "k", "BINANCE_API_SECRET": "s",
                "ALLOW_LIVE_TRADING": "0"}, clear=False):
            with self.assertRaises(trading.LiveLocked):
                trading.order(self.cfg, self.row["id"], 0.00015,
                              confirm="LIVE", mode="binance-live")

    def test_live_mode_needs_config_flag(self):
        with mock.patch.dict(os.environ, {
                "BINANCE_API_KEY": "k", "BINANCE_API_SECRET": "s",
                "ALLOW_LIVE_TRADING": "1"}, clear=False):
            with self.assertRaises(trading.LiveLocked):
                trading.order(self.cfg, self.row["id"], 0.00015,
                              confirm="LIVE", mode="binance-live")

    def test_testnet_mode_needs_keys(self):
        with mock.patch.dict(os.environ, {
                "BINANCE_TESTNET_API_KEY": "",
                "BINANCE_TESTNET_API_SECRET": "",
                "BINANCE_API_KEY": "",
                "BINANCE_API_SECRET": ""}, clear=False):
            with self.assertRaises(TradeError):
                trading.order(self.cfg, self.row["id"], 0.00015,
                              confirm="TESTNET", mode="binance-testnet")

    def test_wrong_phrase_is_rejected(self):
        with self.assertRaises(TradeError):
            trading.order(self.cfg, self.row["id"], 0.00015,
                          confirm="LIVE", mode="binance-testnet")

    def test_status_reports_binance_only_with_both_flags(self):
        cfg = dict(self.cfg)
        cfg["trading"] = dict(self.cfg["trading"], allow_live=True)
        with mock.patch.dict(os.environ, {
                "BINANCE_API_KEY": "k", "BINANCE_API_SECRET": "s",
                "ALPACA_API_KEY": "", "ALPACA_SECRET_KEY": "",
                "ALLOW_LIVE_TRADING": "1"}, clear=False):
            status = trading.status(cfg)
            self.assertTrue(status["live_enabled"])
            self.assertIn("binance-live", status["live_brokers"])
            self.assertTrue(status["binance_configured"])
        with mock.patch.dict(os.environ, {"ALLOW_LIVE_TRADING": "0"},
                             clear=False):
            status = trading.status(cfg)
            self.assertFalse(status["live_enabled"])


class PriceFallbackTests(unittest.TestCase):
    def test_futures_ticker_used_when_spot_rejects_symbol(self):
        with mock.patch.object(binance, "_request",
                               side_effect=binance.BinanceError("Invalid symbol.")), \
                mock.patch.object(binance, "_futures_json",
                                  return_value={"price": "0.730900"}) as fut:
            value = binance.price("RIVERUSDT")
        self.assertAlmostEqual(value, 0.7309)
        fut.assert_called_once()

    def test_spot_ticker_preferred(self):
        with mock.patch.object(binance, "_request",
                               return_value={"price": "100.5"}), \
                mock.patch.object(binance, "_futures_json") as fut:
            value = binance.price("BTCUSDT")
        self.assertAlmostEqual(value, 100.5)
        fut.assert_not_called()


if __name__ == "__main__":
    unittest.main()

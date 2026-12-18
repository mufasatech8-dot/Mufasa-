import os
import tempfile
import unittest
from unittest import mock

from signal_engine.config import load_config
from signal_engine.extras import alpaca, paper, trading
from signal_engine.extras.sizing import TradeError, size_signal
from signal_engine.store import save_signal


def signal(symbol="BTCUSDT", market="crypto", entry=100.0, sl=95.0, tp=110.0):
    return {
        "id": "abc123abc123", "symbol": symbol, "market": market,
        "entry": entry, "sl": sl, "tp1": tp, "tp2": tp * 1.1,
        "side": "long", "status": "active", "timeframe": "15m",
        "strategy": "trend_breakout", "rr": 2.0, "confidence": 70.0,
        "created_at": "2026-11-06T10:00:00Z",
    }


class SizingTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["trading"] = {"budget": 1000.0,
                               "max_loss_per_trade_usd": 20.0,
                               "max_position_pct": 50.0,
                               "max_order_usd": 500.0,
                               "cash_buffer_pct": 10.0,
                               "allow_live": False}

    def test_crypto_size_is_fractional_and_risk_capped(self):
        cfg = dict(self.cfg)
        cfg["trading"] = dict(self.cfg["trading"], budget=5000.0,
                              max_position_pct=90.0, max_order_usd=4000.0,
                              cash_buffer_pct=0.0)
        sized = size_signal(signal(entry=1000.0, sl=990.0, tp=1040.0), cfg)
        self.assertAlmostEqual(sized["qty"], 2.0)
        self.assertLessEqual(sized["risk_usd"], 20.0)
        self.assertEqual(sized["bound_by"], "max loss")

    def test_position_cap_binds_on_cheap_coin(self):
        sized = size_signal(signal(entry=1.0, sl=0.99, tp=1.05), self.cfg)
        self.assertLessEqual(sized["cost"], 500.0)
        self.assertIn(sized["bound_by"], ("position cap", "max order"))

    def test_bad_stop_is_rejected(self):
        with self.assertRaises(TradeError):
            size_signal(signal(entry=100.0, sl=101.0), self.cfg)

    def test_small_budget_gives_zero(self):
        with self.assertRaises(TradeError):
            size_signal(signal(entry=1_000_000_000.0, sl=999_000_000.0),
                        self.cfg, budget=1.0)


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["trading"] = {"db_path": os.path.join(self.tmp.name, "paper.db"),
                               "budget": 1000.0}
        self.row = signal()
        save_signal(self.cfg["db_path"], self.row)

    def tearDown(self):
        self.tmp.cleanup()

    def test_buy_and_sell_updates_cash(self):
        buy = paper.place(self.cfg, self.row, 2, price=100.0)
        self.assertEqual(buy["status"], "filled")
        state = paper.state(self.cfg)
        self.assertAlmostEqual(state["cash"], 800.0)
        self.assertEqual(state["positions"][0]["qty"], 2)

        sell = paper.place(self.cfg, self.row, 2, price=105.0, side="sell")
        self.assertAlmostEqual(sell["pnl"], 10.0)
        self.assertAlmostEqual(paper.cash(self.cfg), 1010.0)

    def test_sell_without_position_fails(self):
        with self.assertRaises(TradeError):
            paper.place(self.cfg, self.row, 1, side="sell")

    def test_cash_limit_is_enforced(self):
        with self.assertRaises(TradeError):
            paper.place(self.cfg, self.row, 20, price=100.0)

    def test_reset_restores_the_budget(self):
        paper.place(self.cfg, self.row, 2, price=100.0)
        paper.reset(self.cfg)
        state = paper.state(self.cfg)
        self.assertAlmostEqual(state["cash"], 1000.0)
        self.assertEqual(state["positions"], [])


class AlpacaOrderTests(unittest.TestCase):
    def test_stock_bracket_has_stop_and_target(self):
        order = alpaca.build_order("AAPL", 2, "buy", sl=180.0, tp1=210.0)
        self.assertEqual(order["symbol"], "AAPL")
        self.assertEqual(order["order_class"], "bracket")
        self.assertEqual(order["stop_loss"]["stop_price"], 180.0)
        self.assertEqual(order["take_profit"]["limit_price"], 210.0)

    def test_crypto_symbol_and_no_bracket(self):
        order = alpaca.build_order("BTCUSDT", 0.015, "buy", sl=60000, tp1=70000)
        self.assertEqual(order["symbol"], "BTC/USD")
        self.assertNotIn("order_class", order)
        self.assertEqual(order["qty"], "0.015")


class TradingFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["trading"] = {"db_path": os.path.join(self.tmp.name, "paper.db"),
                               "budget": 1000.0,
                               "max_loss_per_trade_usd": 20.0,
                               "allow_live": False}
        self.row = signal()
        save_signal(self.cfg["db_path"], self.row)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_sizes_against_paper_cash(self):
        result = trading.plan(self.cfg, self.row["id"])
        self.assertGreater(result["sizing"]["qty"], 0)

    def test_live_needs_lock_and_phrase(self):
        with self.assertRaises(TradeError):
            trading.order(self.cfg, self.row["id"], 1, confirm="PAPER",
                          mode="live")
        with self.assertRaises(trading.LiveLocked):
            trading.order(self.cfg, self.row["id"], 1, confirm="LIVE",
                          mode="live")

    def test_tp2_hit_closes_paper_position_with_profit(self):
        paper.place(self.cfg, self.row, 2, price=100.0)
        settled = trading.settle(self.cfg, self.row, "hit_tp2")
        self.assertTrue(settled["auto_closed"])
        self.assertAlmostEqual(settled["exit"], 121.0)
        self.assertAlmostEqual(settled["pnl"], 42.0)
        state = paper.state(self.cfg)
        self.assertEqual(state["positions"], [])
        self.assertAlmostEqual(state["cash"], 1042.0)
        self.assertAlmostEqual(state["pnl"], 42.0)

    def test_sl_hit_closes_with_loss(self):
        paper.place(self.cfg, self.row, 2, price=100.0)
        settled = trading.settle(self.cfg, self.row, "hit_sl")
        self.assertAlmostEqual(settled["exit"], 95.0)
        self.assertAlmostEqual(settled["pnl"], -10.0)
        self.assertAlmostEqual(paper.cash(self.cfg), 990.0)

    def test_open_status_does_not_settle(self):
        paper.place(self.cfg, self.row, 2, price=100.0)
        self.assertIsNone(trading.settle(self.cfg, self.row, "active"))
        self.assertEqual(len(paper.state(self.cfg)["positions"]), 1)

    def test_settle_is_noop_without_a_position(self):
        self.assertIsNone(trading.settle(self.cfg, self.row, "hit_tp1"))


class TradingStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["trading"] = dict(self.cfg["trading"],
                                   db_path=os.path.join(self.tmp.name, "paper.db"),
                                   allow_live=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_needs_keys_not_just_flags(self):
        with mock.patch.dict(os.environ, {
                "ALLOW_LIVE_TRADING": "1",
                "ALPACA_API_KEY": "",
                "ALPACA_SECRET_KEY": "",
                "BINANCE_API_KEY": "",
                "BINANCE_API_SECRET": ""}):
            self.assertFalse(trading.status(self.cfg)["live_enabled"])
        with mock.patch.dict(os.environ, {
                "ALLOW_LIVE_TRADING": "1",
                "ALPACA_API_KEY": "k",
                "ALPACA_SECRET_KEY": "s",
                "BINANCE_API_KEY": "",
                "BINANCE_API_SECRET": ""}):
            self.assertTrue(trading.status(self.cfg)["live_enabled"])


if __name__ == "__main__":
    unittest.main()
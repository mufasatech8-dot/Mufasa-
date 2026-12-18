import os
import tempfile
import time
import unittest
from contextlib import closing
from unittest import mock

from signal_engine.config import load_config
from signal_engine.extras import auto, paper, trading
from signal_engine.extras.sizing import TradeError
from signal_engine.store import save_signal


def _iso(offset_seconds=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ",
                         time.gmtime(time.time() + offset_seconds))


def signal(sid="sigauto00001", symbol="BTCUSDT", market="crypto",
           entry=100.0, sl=95.0, tp=110.0, confidence=70.0,
           created_at=None):
    return {
        "id": sid, "symbol": symbol, "market": market, "entry": entry,
        "sl": sl, "tp1": tp, "tp2": tp * 1.1, "side": "long",
        "status": "active", "timeframe": "15m", "strategy": "trend_breakout",
        "rr": 2.0, "confidence": confidence,
        "created_at": created_at or _iso(),
    }


AUTO = {
    "enabled": True, "mode": "paper", "arm_minutes": 60,
    "max_arm_minutes": 120, "poll_seconds": 5, "markets": ["crypto"],
    "strategies": [], "symbols": [], "min_confidence": 50.0,
    "max_signal_age_minutes": 30,
    "min_entry_rr": 1.0, "min_target_pct": 0.008,
    "max_entry_drift_pct": 0.0035,
    "risk_per_trade_usd": 5.0, "max_order_usd": 50.0,
    "min_order_usd": 5.0,
    "max_open_positions": 3, "max_trades_per_day": 8,
    "daily_loss_limit_usd": 25.0, "max_consecutive_losses": 2,
    "cooldown_minutes": 120, "fee_bps": 10, "slippage_bps": 8,
    "partial_r": 0.0, "partial_frac": 0.0, "trail_r": 0.0,
    "flatten_on_daily_loss": True,
}


class AutoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["trading"] = {
            "db_path": os.path.join(self.tmp.name, "paper.db"),
            "budget": 1000.0,
            "max_loss_per_trade_usd": 20.0,
            "max_position_pct": 50.0,
            "cash_buffer_pct": 0.0,
            "allow_live": False,
            "auto": dict(AUTO, db_path=os.path.join(self.tmp.name, "auto.db")),
        }
        self.prices = mock.patch.dict(trading._PRICES, {}, clear=True)
        self.prices.start()

    def tearDown(self):
        self.prices.stop()
        self.tmp.cleanup()

    def price(self, value, symbol="BTCUSDT"):
        trading._PRICES[symbol.upper()] = (float(value), time.time())

    def add(self, **kwargs):
        row = signal(**kwargs)
        save_signal(self.cfg["db_path"], row)
        return row

    def arm(self):
        return auto.arm(self.cfg, 60, "ARM PAPER")

    def enter(self, symbol="BTCUSDT", value=100.0):
        self.add(symbol=symbol)
        self.arm()
        self.price(value, symbol)
        return auto.poll_once(self.cfg)

    def test_restart_keeps_open_position(self):
        self.enter()
        # A fresh process loses the cached "schema ready" marker; the ledger
        # and the paper position live on disk and must survive.
        auto._READY.clear()
        self.price(100.5)
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["exited"], [])
        self.assertEqual(len(auto.status(self.cfg)["open"]), 1)
        self.assertEqual(len(paper.state(self.cfg)["positions"]), 1)

    def test_stale_pending_with_paper_position_is_resumed(self):
        self.enter()
        with closing(auto.connect(self.cfg)) as conn, conn:
            conn.execute(
                "UPDATE auto_orders SET status = 'pending', opened_at = ?",
                (_iso(-900),))
            conn.commit()
        auto._drop_stale_pending(self.cfg)
        order = self._order()
        self.assertEqual(order["status"], "open")
        self.assertEqual(order["miss_count"], 0)
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any(event["action"] == "RESUME" for event in events))

    def test_transient_missing_position_is_not_closed_at_once(self):
        self.enter()
        with closing(paper.connect(self.cfg)) as conn, conn:
            conn.execute("DELETE FROM paper_positions")
            conn.commit()
        # Price hits the stop, so the exit path runs with no paper position.
        self.price(94.0)
        for _ in range(2):
            auto.poll_once(self.cfg)
            self.assertEqual(self._order()["status"], "open")
        auto.poll_once(self.cfg)
        order = self._order()
        self.assertEqual(order["status"], "closed")
        self.assertEqual(order["note"], "position missing")

    def test_arm_needs_literal_word_and_paper_mode(self):
        with self.assertRaises(TradeError):
            auto.arm(self.cfg, 60, "")
        with self.assertRaises(TradeError):
            auto.arm(self.cfg, 60, "ARM LIVE")
        with self.assertRaises(TradeError):
            auto.arm(self.cfg, 60, "ARM TESTNET", mode="binance-testnet")
        status = self.arm()
        self.assertTrue(status["armed"])
        self.assertEqual(status["mode"], "paper")
        self.assertGreater(status["seconds_left"], 0)

    def test_disabled_config_refuses_arming(self):
        self.cfg["trading"]["auto"]["enabled"] = False
        with self.assertRaises(TradeError):
            self.arm()

    def test_entry_fills_with_slippage_and_fee(self):
        result = self.enter()
        self.assertEqual(len(result["entered"]), 1)
        account = paper.state(self.cfg, prices={"BTCUSDT": 100.0})
        self.assertEqual(len(account["positions"]), 1)
        position = account["positions"][0]
        # Sized at the real fill (100.08), not the signal entry, so the
        # $50 max-order cap cannot leak ~$0.04 of slippage.
        self.assertAlmostEqual(position["qty"], 0.4996)
        self.assertAlmostEqual(position["avg_price"], 100.08)
        order = account["orders"][0]
        self.assertEqual(order["mode"], "auto")
        expected_fee = round(0.4996 * 100.08 * 10 / 10000.0, 6)
        self.assertAlmostEqual(order["fee"], expected_fee)
        events = auto.events(self.cfg, 10)["events"]
        self.assertTrue(any(event["action"] == "ENTER" for event in events))

    def test_same_signal_opens_only_one_order(self):
        self.enter()
        again = auto.poll_once(self.cfg)
        self.assertEqual(again["entered"], [])
        self.assertEqual(len(auto.status(self.cfg)["open"]), 1)
        account = paper.state(self.cfg, prices={"BTCUSDT": 100.0})
        self.assertEqual(len(account["orders"]), 1)

    def test_second_signal_on_same_symbol_is_skipped(self):
        self.enter()
        self.add(sid="sigauto00002")
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(len(paper.state(self.cfg)["orders"]), 1)

    def test_max_open_positions_caps_entries(self):
        self.cfg["trading"]["auto"]["max_open_positions"] = 1
        self.add(sid="sigauto00001", symbol="BTCUSDT")
        self.add(sid="sigauto00002", symbol="ETHUSDT")
        self.arm()
        self.price(100.0, "BTCUSDT")
        self.price(100.0, "ETHUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["entered"]), 1)
        self.assertEqual(len(auto.status(self.cfg)["open"]), 1)

    def test_max_trades_per_day_caps_entries(self):
        self.cfg["trading"]["auto"]["max_trades_per_day"] = 1
        self.add(sid="sigauto00001", symbol="BTCUSDT")
        self.add(sid="sigauto00002", symbol="ETHUSDT")
        self.arm()
        self.price(100.0, "BTCUSDT")
        self.price(100.0, "ETHUSDT")
        auto.poll_once(self.cfg)
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(auto.status(self.cfg)["day_trades"], 1)

    def test_late_entry_with_poor_reward_is_skipped(self):
        self.add()
        self.arm()
        self.price(109.0)
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(paper.state(self.cfg)["positions"], [])
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any(event["action"] == "SKIP" for event in events))

    def test_entry_past_target_is_skipped(self):
        self.add(tp=105.0)
        self.arm()
        self.price(106.0)
        auto.poll_once(self.cfg)
        self.assertEqual(paper.state(self.cfg)["positions"], [])

    def test_tiny_target_is_skipped(self):
        self.add(entry=100.0, sl=99.97, tp=100.2)
        self.arm()
        self.price(100.0)
        auto.poll_once(self.cfg)
        self.assertEqual(paper.state(self.cfg)["positions"], [])

    def test_entry_below_signal_by_too_much_is_skipped(self):
        self.add(entry=100.0, sl=95.0, tp=110.0)
        self.arm()
        self.price(99.5)
        auto.poll_once(self.cfg)
        self.assertEqual(paper.state(self.cfg)["positions"], [])
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any("neeche" in (event["reason"] or "")
                            for event in events))

    def test_dust_notional_is_skipped(self):
        self.add(entry=100.0, sl=95.0, tp=110.0)
        self.arm()
        self.price(100.0)
        with mock.patch.object(paper, "cash", return_value=1.0):
            auto.poll_once(self.cfg)
        self.assertEqual(paper.state(self.cfg)["positions"], [])
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any("notional bahut chhota" in (event["reason"] or "")
                            for event in events))

    def _partial_cfg(self, trail=0.0):
        auto_cfg = self.cfg["trading"]["auto"]
        auto_cfg["partial_r"] = 1.0
        auto_cfg["partial_frac"] = 0.5
        auto_cfg["trail_r"] = trail

    def _order(self):
        with closing(auto.connect(self.cfg)) as conn:
            return dict(conn.execute(
                "SELECT * FROM auto_orders").fetchone())

    def test_partial_books_half_at_one_r_and_stops_breakeven(self):
        self._partial_cfg()
        self.enter()
        self.price(106.0)
        auto.poll_once(self.cfg)
        order = self._order()
        self.assertEqual(order["partial"], 1)
        self.assertAlmostEqual(order["qty"], 0.2498, places=4)
        self.assertAlmostEqual(order["sl_live"], 100.08, places=2)
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any(event["action"] == "PARTIAL" for event in events))
        self.price(100.0)
        auto.poll_once(self.cfg)
        order = self._order()
        self.assertEqual(order["status"], "closed")
        self.assertEqual(order["note"], "breakeven")
        self.assertGreater(order["pnl"], 0)
        self.assertEqual(paper.state(self.cfg)["positions"], [])

    def test_trail_stop_locks_in_profit_after_partial(self):
        self._partial_cfg(trail=1.0)
        self.add(entry=100.0, sl=95.0, tp=200.0)
        self.arm()
        self.price(100.0)
        auto.poll_once(self.cfg)
        self.price(106.0)
        auto.poll_once(self.cfg)
        self.price(112.0)
        auto.poll_once(self.cfg)
        order = self._order()
        self.assertAlmostEqual(order["sl_live"], 106.92, places=2)
        self.price(106.0)
        auto.poll_once(self.cfg)
        order = self._order()
        self.assertEqual(order["status"], "closed")
        self.assertEqual(order["note"], "trail stop")
        self.assertGreater(order["pnl"], 0.5)

    def test_stop_loss_exits_with_slippage(self):
        self.enter()
        self.price(94.0)
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["exited"]), 1)
        self.assertAlmostEqual(result["exited"][0]["price"], 94.0 * (1 - 8 / 10000.0))
        self.assertLess(result["exited"][0]["pnl"], 0)
        account = paper.state(self.cfg, prices={"BTCUSDT": 94.0})
        self.assertEqual(account["positions"], [])
        status = auto.status(self.cfg)
        self.assertEqual(status["consecutive_losses"], 1)
        self.assertLess(status["day_pnl"], 0)

    def test_target_exits_below_tp_by_slippage(self):
        self.enter()
        self.price(111.0)
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["exited"]), 1)
        self.assertAlmostEqual(result["exited"][0]["price"],
                               110.0 * (1 - 8 / 10000.0))
        self.assertGreater(result["exited"][0]["pnl"], 0)
        self.assertEqual(auto.status(self.cfg)["open"], [])

    def test_win_after_cooldown_clears_the_pause(self):
        for sid, symbol in (("sigauto00001", "BTCUSDT"),
                            ("sigauto00002", "ETHUSDT"),
                            ("sigauto00003", "SOLUSDT")):
            self.add(sid=sid, symbol=symbol)
            self.price(100.0, symbol)
        self.arm()
        auto.poll_once(self.cfg)
        self.assertEqual(len(auto.status(self.cfg)["open"]), 3)

        self.price(94.0, "BTCUSDT")
        auto.poll_once(self.cfg)
        self.price(94.0, "ETHUSDT")
        auto.poll_once(self.cfg)
        paused = auto.status(self.cfg)
        self.assertEqual(paused["consecutive_losses"], 2)
        self.assertGreater(paused["paused_until"], time.time())

        self.price(111.0, "SOLUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["exited"]), 1)
        resumed = auto.status(self.cfg)
        self.assertEqual(resumed["consecutive_losses"], 0)
        self.assertEqual(resumed["paused_until"], 0)
        events = auto.events(self.cfg, 30)["events"]
        self.assertTrue(any(event["action"] == "RESUME" for event in events))

        self.add(sid="sigauto00004", symbol="ADAUSDT")
        self.price(100.0, "ADAUSDT")
        self.assertEqual(len(auto.poll_once(self.cfg)["entered"]), 1)

    def test_daily_loss_limit_disarms_and_flattens(self):
        self.cfg["trading"]["auto"]["daily_loss_limit_usd"] = 1.0
        self.enter()
        self.price(94.0)
        result = auto.poll_once(self.cfg)
        self.assertTrue(result["disarmed"])
        status = auto.status(self.cfg)
        self.assertFalse(status["armed"])
        self.assertEqual(status["open"], [])
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any(event["action"] == "DISARM"
                            and event["stage"] == "risk" for event in events))

    def test_abandon_closes_bookkeeping_without_selling(self):
        self.enter()
        self.price(101.0)
        self.assertEqual(auto.abandon(self.cfg), 1)
        self.assertEqual(auto.status(self.cfg)["open"], [])
        positions = paper.state(self.cfg, prices={"BTCUSDT": 101.0})["positions"]
        self.assertEqual(len(positions), 1)

    def test_flatten_closes_open_position(self):
        self.enter()
        self.price(101.0)
        result = auto.flatten(self.cfg, "manual flatten")
        self.assertEqual(result["count"], 1)
        self.assertEqual(auto.status(self.cfg)["open"], [])
        self.assertEqual(paper.state(self.cfg, prices={"BTCUSDT": 101.0})["positions"], [])

    def test_stale_low_confidence_and_non_crypto_are_skipped(self):
        self.add(sid="sigauto00001", created_at=_iso(-3600))
        self.add(sid="sigauto00002", symbol="ETHUSDT", confidence=40.0)
        self.add(sid="sigauto00003", symbol="EURUSD=X", market="forex")
        self.arm()
        self.price(100.0, "BTCUSDT")
        self.price(100.0, "ETHUSDT")
        self.price(1.1, "EURUSD=X")
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(paper.state(self.cfg)["positions"], [])

    def test_strategy_filter_skips_other_strategies(self):
        self.cfg["trading"]["auto"]["strategies"] = ["sweep_reversal"]
        self.add(sid="sigauto00001", symbol="BTCUSDT")
        self.arm()
        self.price(100.0, "BTCUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(paper.state(self.cfg)["positions"], [])
        self.assertEqual(auto.status(self.cfg)["limits"]["strategies"],
                         ["sweep_reversal"])

        row = signal(sid="sigauto00002", symbol="ETHUSDT")
        row["strategy"] = "sweep_reversal"
        save_signal(self.cfg["db_path"], row)
        self.price(100.0, "ETHUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["entered"]), 1)

    def test_timeframe_filter_skips_unlisted_timeframes(self):
        self.cfg["trading"]["auto"]["timeframes"] = ["1h"]
        self.add(sid="sigauto00001", symbol="BTCUSDT")
        self.arm()
        self.price(100.0, "BTCUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(paper.state(self.cfg)["positions"], [])

        row = signal(sid="sigauto00002", symbol="ETHUSDT")
        row["timeframe"] = "1h"
        save_signal(self.cfg["db_path"], row)
        self.price(100.0, "ETHUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["entered"]), 1)

    def test_tokenized_equity_is_not_traded(self):
        self.cfg["trading"]["auto"]["skip_equity_tokens"] = True
        self.add(sid="sigauto00001", symbol="AMATBUSDT")
        self.arm()
        self.price(100.0, "AMATBUSDT")
        with mock.patch.object(auto, "equity_symbols",
                               return_value=({"AMATBUSDT"}, "fetch")):
            result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(paper.state(self.cfg)["positions"], [])
        events = auto.events(self.cfg, 20)["events"]
        self.assertTrue(any("bStocks" in (event["reason"] or "")
                            for event in events))

    def test_exclude_symbols_blocks_entries(self):
        self.cfg["trading"]["auto"]["exclude_symbols"] = ["BTCUSDT"]
        self.add(symbol="BTCUSDT")
        self.arm()
        self.price(100.0, "BTCUSDT")
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertEqual(paper.state(self.cfg)["positions"], [])

    def test_time_stop_closes_a_stale_position(self):
        self.cfg["trading"]["auto"]["max_hold_hours"] = 12
        self.enter()
        with closing(auto.connect(self.cfg)) as conn, conn:
            conn.execute("UPDATE auto_orders SET opened_at = ?",
                         (_iso(-13 * 3600),))
            conn.commit()
        self.price(101.0)
        result = auto.poll_once(self.cfg)
        self.assertEqual(len(result["exited"]), 1)
        order = self._order()
        self.assertEqual(order["status"], "closed")
        self.assertEqual(order["note"], "time stop")
        self.assertEqual(paper.state(self.cfg)["positions"], [])

    def test_disarm_blocks_further_entries(self):
        self.add()
        self.arm()
        auto.disarm(self.cfg, "test")
        self.price(100.0)
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])

    def test_arm_expires_after_deadline(self):
        self.add()
        auto.arm(self.cfg, 60, "ARM PAPER")
        auto._set_state(self.cfg, armed_until=int(time.time()) - 1)
        self.price(100.0)
        result = auto.poll_once(self.cfg)
        self.assertEqual(result["entered"], [])
        self.assertFalse(auto.status(self.cfg)["armed"])


if __name__ == "__main__":
    unittest.main()

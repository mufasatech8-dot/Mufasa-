from __future__ import annotations

import time
import unittest
from unittest.mock import patch

from signal_engine.config import load_config
from signal_engine.engine import (closed_candles, market_spec, plan_scan,
                                  strategy_params_for, scan)
from tests.helpers import make_series
from signal_engine.models import Candle, SignalDraft


class StrategyParamsTests(unittest.TestCase):
    def test_flat_params_apply_to_every_market(self):
        cfg = {"strategy_params": {"tp1_r": 2.0}}
        self.assertEqual(strategy_params_for(cfg, "crypto"), {"tp1_r": 2.0})
        self.assertEqual(strategy_params_for(cfg, "forex"), {"tp1_r": 2.0})

    def test_per_market_params_do_not_leak(self):
        cfg = {"strategy_params": {
            "crypto": {"breakout_lookback": 30, "atr_pct_min": 0.003},
            "stocks": {"or_minutes": 30},
        }}
        self.assertEqual(strategy_params_for(cfg, "crypto"),
                         {"breakout_lookback": 30, "atr_pct_min": 0.003})
        self.assertEqual(strategy_params_for(cfg, "stocks"), {"or_minutes": 30})
        self.assertEqual(strategy_params_for(cfg, "forex"), {})

    def test_missing_section_is_empty(self):
        self.assertEqual(strategy_params_for({}, "crypto"), {})

    def test_strategy_section_wins_over_market_section(self):
        cfg = {"strategy_params": {
            "crypto": {"rsi_max": 45.0, "sweep_lookback": 20},
            "v4_scalp": {"rsi_max": 55.0, "vol_mult": 1.5},
        }}
        self.assertEqual(strategy_params_for(cfg, "crypto", "v4_scalp"),
                         {"rsi_max": 55.0, "vol_mult": 1.5})
        self.assertEqual(strategy_params_for(cfg, "crypto", "sweep_reversal"),
                         {"rsi_max": 45.0, "sweep_lookback": 20})

    def test_returned_dict_is_a_copy(self):
        cfg = {"strategy_params": {"crypto": {"tp1_r": 2.0}}}
        params = strategy_params_for(cfg, "crypto")
        params["tp1_r"] = 9.0
        self.assertEqual(cfg["strategy_params"]["crypto"]["tp1_r"], 2.0)


class MultiTimeframeScanTests(unittest.TestCase):
    def test_list_of_specs_plans_every_timeframe(self):
        cfg = {"cache_dir": "/tmp/none", "scan": {"markets": {"forex": [
            {"symbols": ["EURUSD"], "timeframe": "1h"},
            {"symbols": ["EURUSD"], "timeframe": "15m"},
        ]}}}
        plans = plan_scan(cfg, offline=True)
        self.assertEqual([spec["timeframe"] for _, spec, _, _ in plans],
                         ["1h", "15m"])
        self.assertTrue(all(symbols == ["EURUSD"] for _, _, symbols, _ in plans))

    def test_market_spec_returns_primary_spec(self):
        cfg = {"scan": {"markets": {"crypto": [
            {"timeframe": "1h", "all_symbols": True},
            {"timeframe": "15m"},
        ]}}}
        self.assertEqual(market_spec(cfg, "crypto")["timeframe"], "1h")
        self.assertEqual(market_spec(cfg, "forex"), {})

    def test_config_list_keeps_default_universe_settings(self):
        cfg = load_config()
        crypto = cfg["scan"]["markets"]["crypto"]
        self.assertIsInstance(crypto, list)
        self.assertTrue(crypto[0].get("all_symbols"))
        self.assertEqual([spec["timeframe"] for spec in crypto],
                         ["1h", "15m", "5m"])

    def test_scalp_spec_uses_its_own_watchlist(self):
        cfg = {"cache_dir": "/tmp/no-universe-cache", "scan": {"markets": {
            "crypto": [
                {"timeframe": "1h", "all_symbols": True,
                 "symbols": ["RIVERUSDT"]},
                {"timeframe": "5m", "all_symbols": False,
                 "symbols": ["BTCUSDT", "ETHUSDT"]},
            ]}}}
        plans = plan_scan(cfg, offline=True)
        self.assertEqual([spec["timeframe"] for _, spec, _, _ in plans],
                         ["1h", "5m"])
        self.assertEqual(plans[0][2], ["RIVERUSDT"])
        self.assertEqual(plans[1][2], ["BTCUSDT", "ETHUSDT"])


class ClosedCandleTests(unittest.TestCase):
    def test_drops_every_forming_bar(self):
        now = int(time.time() * 1000)
        step = 900_000
        candles = make_series([1, 2, 3, 4], start_ts=now - 2 * step,
                              interval="15m")
        kept = closed_candles(candles, "15m", now)
        self.assertEqual([c.ts for c in kept], [now - 2 * step, now - step])

    def test_yahoo_top_of_hour_partial_point(self):
        now = int(time.time() * 1000)
        step = 3_600_000
        candles = make_series([1, 2, 3], start_ts=now - step, interval="1h")
        candles.append(make_series([2], start_ts=now + 123_000,
                                   interval="1h")[0])
        kept = closed_candles(candles, "1h", now)
        self.assertEqual([c.ts for c in kept], [now - step])


class SignalDirectionRegressionTests(unittest.TestCase):
    def test_short_draft_is_saved_as_short_signal(self):
        class ShortStrategy:
            name = "v4_scalp"
            def warmup(self):
                return 0
            def evaluate(self, candles, index):
                return SignalDraft(100.0, 102.0, 97.0, 95.0, 85.0,
                                   note="short regression", side="short")

        now = int(time.time() * 1000)
        candles = [
            Candle(now - 180_000, 100, 101, 99, 100, 10),
            Candle(now - 120_000, 100, 101, 99, 100, 10),
            Candle(now - 60_000, 100, 101, 99, 100, 10),
        ]
        cfg = {"db_path": ":memory:", "cache_dir": "/tmp/mufasa-test-cache",
               "min_confidence": 0, "scan": {"max_age_minutes": 0}}
        with patch("signal_engine.engine._load_many",
                   return_value=iter([("BTCUSDT", candles, "test", None)])), \
             patch("signal_engine.engine.build_strategy",
                   return_value=ShortStrategy()), \
             patch("signal_engine.engine.market_open", return_value=True), \
             patch("signal_engine.engine.has_session_signal", return_value=False):
            rows = scan(
                "crypto", ["BTCUSDT"], "1m", limit=10,
                strategy_name="v4_scalp", config=cfg, lookback_bars=3,
                drop_last=False, write=False, dedupe_sessions=False,
                max_age_minutes=0,
            )
        self.assertGreaterEqual(len(rows), 1)
        self.assertTrue(all(row["side"] == "short" for row in rows))
        self.assertTrue(all(row["rr"] == 1.5 for row in rows))


if __name__ == "__main__":
    unittest.main()

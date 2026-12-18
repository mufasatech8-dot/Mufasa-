import unittest

from signal_engine.backtest import run_backtest, simulate_trade
from signal_engine.models import SignalDraft
from signal_engine.strategies.base import CandleStrategy
from tests.helpers import make_series, utc_ms


class StubStrategy(CandleStrategy):
    name = "stub"

    def __init__(self, hits=(2,), confidence=60.0):
        super().__init__({})
        self.hits = set(hits)
        self.confidence = confidence

    def evaluate(self, candles, index):
        if index in self.hits:
            return SignalDraft(entry=100.0, sl=95.0, tp1=107.5, tp2=115.0,
                               confidence=self.confidence)
        return None


class SimulateTradeTests(unittest.TestCase):
    def test_target_hit(self):
        candles = make_series([100, 100, 108], interval="15m", spread=1.0)
        draft = SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0)
        trade = simulate_trade(candles, 0, draft)
        self.assertEqual(trade.outcome, "target")
        self.assertAlmostEqual(trade.r, 1.5)
        self.assertEqual(trade.exit_index, 2)

    def test_stop_hit(self):
        candles = make_series([100, 100, 94], interval="15m", spread=1.0)
        draft = SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0)
        trade = simulate_trade(candles, 0, draft)
        self.assertEqual(trade.outcome, "stop")
        self.assertAlmostEqual(trade.r, -1.0)

    def test_stop_wins_when_bar_touches_both(self):
        candles = make_series([100, 100, 100], interval="15m", spread=10.0)
        draft = SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0)
        trade = simulate_trade(candles, 0, draft)
        self.assertEqual(trade.outcome, "stop")

    def test_expiry_exits_at_close(self):
        candles = make_series([100, 100, 100, 101], interval="15m", spread=0.5)
        draft = SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0)
        trade = simulate_trade(candles, 0, draft, max_hold=2)
        self.assertEqual(trade.outcome, "expired")
        self.assertAlmostEqual(trade.exit_price, 100.0)

    def test_fees_reduce_r(self):
        candles = make_series([100, 100, 108], interval="15m", spread=1.0)
        draft = SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0)
        trade = simulate_trade(candles, 0, draft, fee_bps=10.0)
        self.assertAlmostEqual(trade.r, 1.46)


class ShortSimulateTradeTests(unittest.TestCase):
    def test_short_target_hit(self):
        candles = make_series([100, 100, 92], interval="15m", spread=1.0)
        draft = SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0, side="short")
        trade = simulate_trade(candles, 0, draft)
        self.assertEqual(trade.outcome, "target")
        self.assertEqual(trade.side, "short")
        self.assertAlmostEqual(trade.r, 1.5)
        self.assertEqual(trade.exit_index, 2)

    def test_short_stop_hit(self):
        candles = make_series([100, 100, 106], interval="15m", spread=1.0)
        draft = SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0, side="short")
        trade = simulate_trade(candles, 0, draft)
        self.assertEqual(trade.outcome, "stop")
        self.assertAlmostEqual(trade.r, -1.0)

    def test_short_stop_wins_when_bar_touches_both(self):
        candles = make_series([100, 100, 100], interval="15m", spread=10.0)
        draft = SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0, side="short")
        trade = simulate_trade(candles, 0, draft)
        self.assertEqual(trade.outcome, "stop")

    def test_short_expiry_measures_r_downwards(self):
        candles = make_series([100, 100, 100, 98], interval="15m", spread=0.5)
        draft = SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0, side="short")
        trade = simulate_trade(candles, 0, draft, max_hold=3)
        self.assertEqual(trade.outcome, "expired")
        self.assertAlmostEqual(trade.r, 0.4)

    def test_short_fees_reduce_r(self):
        candles = make_series([100, 100, 92], interval="15m", spread=1.0)
        draft = SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0, side="short")
        trade = simulate_trade(candles, 0, draft, fee_bps=10.0)
        self.assertAlmostEqual(trade.r, 1.46)

    def test_draft_geometry_is_side_aware(self):
        short = SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0, side="short")
        long = SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0)
        self.assertTrue(short.valid())
        self.assertTrue(long.valid())
        self.assertAlmostEqual(short.rr, 1.5)
        self.assertAlmostEqual(long.rr, 1.5)
        self.assertFalse(SignalDraft(100.0, 95.0, 107.5, 115.0, 60.0,
                                     side="short").valid())
        self.assertFalse(SignalDraft(100.0, 105.0, 92.5, 85.0, 60.0,
                                     side="sideways").valid())


class RunBacktestTests(unittest.TestCase):
    def setUp(self):
        self.candles = make_series(
            [100, 100, 100, 108, 108, 108, 100],
            start_ts=utc_ms(2026, 11, 5, 0, 0), interval="15m", spread=1.0,
        )

    def test_single_trade(self):
        result = run_backtest(self.candles, StubStrategy(), "crypto", "TEST",
                              "15m", min_confidence=55)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.trades[0].outcome, "target")
        self.assertAlmostEqual(result.avg_r, 1.5)
        self.assertAlmostEqual(result.win_rate, 1.0)

    def test_confidence_threshold_blocks(self):
        result = run_backtest(self.candles, StubStrategy(confidence=40),
                              "crypto", "TEST", "15m", min_confidence=55)
        self.assertEqual(result.count, 0)

    def test_one_trade_per_session(self):
        result = run_backtest(self.candles, StubStrategy(hits=(2, 4)),
                              "crypto", "TEST", "15m", min_confidence=55)
        self.assertEqual(result.count, 1)

    def test_stats_dict(self):
        result = run_backtest(self.candles, StubStrategy(), "crypto", "TEST",
                              "15m", min_confidence=55)
        payload = result.to_dict()
        self.assertEqual(payload["trades"], 1)
        self.assertEqual(payload["win_rate"], 100.0)
        self.assertEqual(payload["outcomes"], {"target": 1})


if __name__ == "__main__":
    unittest.main()

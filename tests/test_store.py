import os
import sqlite3
import tempfile
import unittest

from signal_engine.models import Signal
from signal_engine.store import (connect, get_signal, has_session_signal,
                                 list_signals, mark_delivered, save_signal,
                                 update_status)


def sample_signal(symbol="BTCUSDT", created_at="2026-11-05T10:15:00Z"):
    signal = Signal(
        symbol=symbol, market="crypto", timeframe="15m",
        strategy="trend_breakout", entry=100.0, sl=95.0, tp1=107.5,
        tp2=115.0, confidence=72.0, created_at=created_at,
    )
    return signal.to_dict()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "signals.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_insert_deduplicate_and_list(self):
        payload = sample_signal()
        self.assertTrue(save_signal(self.db, payload))
        self.assertFalse(save_signal(self.db, payload))

        rows = list_signals(self.db)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["symbol"], "BTCUSDT")

        fetched = get_signal(self.db, payload["id"])
        self.assertEqual(fetched["status"], "active")

        self.assertTrue(update_status(self.db, payload["id"], "hit_tp1"))
        self.assertEqual(get_signal(self.db, payload["id"])["status"], "hit_tp1")
        self.assertEqual(len(list_signals(self.db, status="active")), 0)
        self.assertEqual(len(list_signals(self.db, status="hit_tp1")), 1)

    def test_undelivered_filter_and_mark(self):
        first = sample_signal("AAA", "2026-11-05T10:15:00Z")
        second = sample_signal("BBB", "2026-11-05T10:30:00Z")
        save_signal(self.db, first)
        save_signal(self.db, second)

        self.assertEqual(len(list_signals(self.db, undelivered=True)), 2)
        self.assertEqual(mark_delivered(self.db, [first["id"]],
                                        "2026-11-05T11:00:00Z"), 1)
        pending = list_signals(self.db, undelivered=True)
        self.assertEqual([row["symbol"] for row in pending], ["BBB"])
        self.assertEqual(len(list_signals(self.db, market="crypto")), 2)
        self.assertEqual(len(list_signals(self.db, market="forex")), 0)

    def test_has_session_signal(self):
        save_signal(self.db, sample_signal("AAA", "2026-11-05T10:15:00Z"))
        self.assertTrue(has_session_signal(
            self.db, "crypto", "AAA", "15m", "trend_breakout", "2026-11-05"))
        self.assertFalse(has_session_signal(
            self.db, "crypto", "AAA", "15m", "trend_breakout", "2026-11-06"))
        self.assertFalse(has_session_signal(
            self.db, "crypto", "BBB", "15m", "trend_breakout", "2026-11-05"))

    def test_legacy_database_gets_delivered_column(self):
        conn = sqlite3.connect(self.db)
        conn.execute("""CREATE TABLE signals (
            id TEXT PRIMARY KEY, symbol TEXT, market TEXT, timeframe TEXT,
            strategy TEXT, side TEXT, entry REAL, sl REAL, tp1 REAL, tp2 REAL,
            rr REAL, confidence REAL, status TEXT, created_at TEXT, note TEXT)""")
        conn.commit()
        conn.close()

        with connect(self.db) as upgraded:
            columns = {row["name"] for row in
                       upgraded.execute("PRAGMA table_info(signals)")}
        self.assertIn("delivered_at", columns)


if __name__ == "__main__":
    unittest.main()

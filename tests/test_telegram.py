import os
import tempfile
import unittest

from signal_engine.config import load_config
from signal_engine.models import Signal
from signal_engine.store import list_signals, save_signal
from signal_engine.telegram import (DeliveryError, deliver_pending,
                                    format_signal)


def sample(symbol="BTCUSDT", created_at="2026-11-05T10:15:00Z"):
    signal = Signal(
        symbol=symbol, market="crypto", timeframe="15m",
        strategy="trend_breakout", entry=100.0, sl=95.0, tp1=107.5,
        tp2=112.5, confidence=72.0, created_at=created_at,
    )
    return signal.to_dict()


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["telegram"] = {
            "enabled": True, "bot_token": "TOKEN123",
            "chat_id": "42", "max_per_run": 10,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_format_has_plan_levels(self):
        text = format_signal(sample())
        self.assertIn("BTCUSDT long | crypto | 15m", text)
        self.assertIn("entry 100", text)
        self.assertIn("stop 95 (-5.00%)", text)
        self.assertIn("tp1 107.5", text)
        self.assertIn("tp2 112.5", text)
        self.assertIn("confidence 72.0%", text)

    def test_deliver_pending_marks_only_sent_signals(self):
        save_signal(self.cfg["db_path"], sample("AAA", "2026-11-05T10:15:00Z"))
        save_signal(self.cfg["db_path"], sample("BBB", "2026-11-05T10:30:00Z"))
        sent = []

        def transport(token, chat_id, text):
            sent.append((token, chat_id, text))
            return {"ok": True}

        result = deliver_pending(self.cfg, transport=transport)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sent"], 2)
        self.assertEqual(result["failed"], 0)
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0][0], "TOKEN123")
        self.assertEqual(sent[0][1], "42")
        self.assertEqual(list_signals(self.cfg["db_path"], undelivered=True), [])

        again = deliver_pending(self.cfg, transport=transport)
        self.assertEqual(again["sent"], 0)
        self.assertEqual(len(sent), 2)

    def test_failed_send_stays_pending_and_redacts_token(self):
        save_signal(self.cfg["db_path"], sample())

        def broken(token, chat_id, text):
            raise DeliveryError("telegram: bad token TOKEN123")

        result = deliver_pending(self.cfg, transport=broken)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertNotIn("TOKEN123", result["errors"][0]["error"])
        self.assertEqual(len(list_signals(self.cfg["db_path"], undelivered=True)), 1)

    def test_disabled_and_unconfigured(self):
        self.cfg["telegram"]["enabled"] = False
        self.assertEqual(deliver_pending(self.cfg)["status"], "disabled")
        self.cfg["telegram"]["enabled"] = True
        self.cfg["telegram"]["bot_token"] = ""
        self.assertEqual(deliver_pending(self.cfg)["status"], "unconfigured")


if __name__ == "__main__":
    unittest.main()

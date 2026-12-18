import unittest
from unittest import mock

from signal_engine.config import load_config
from signal_engine.runner import run_forever, run_once


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["telegram"] = {"enabled": False, "bot_token": "",
                                "chat_id": "", "max_per_run": 10}

    def test_once_counts_new_signals(self):
        fake = [{"new": True}, {"new": False}]
        with mock.patch("signal_engine.runner.scan_configured", return_value=fake):
            summary = run_once(self.cfg, out=lambda _: None)
        self.assertEqual(summary["scanned"], 2)
        self.assertEqual(summary["new"], 1)
        self.assertEqual(summary["delivery"]["status"], "disabled")

    def test_loop_honours_zero_interval_and_max_iterations(self):
        messages = []
        with mock.patch("signal_engine.runner.scan_configured",
                        return_value=[]) as mocked:
            result = run_forever(self.cfg, interval=0, max_iterations=3,
                                 out=messages.append)
        self.assertEqual(result["runs"], 3)
        self.assertEqual(mocked.call_count, 3)
        self.assertIn("every 0s", messages[0])


if __name__ == "__main__":
    unittest.main()

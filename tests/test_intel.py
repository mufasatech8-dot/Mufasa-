import os
import tempfile
import unittest
from unittest import mock

from signal_engine.config import load_config
from signal_engine.extras import intel
from signal_engine.extras.skills import SkillError


class AnalystFallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["extras"]["workspace"] = self.tmp.name
        self.cfg["extras"]["analyst_tickers"] = ["AAPL", "NVDA"]
        intel._CACHE.clear()

    def tearDown(self):
        intel._CACHE.clear()
        self.tmp.cleanup()

    def _fake(self):
        captured = {}

        def fake_run_json(role, script, args, **kwargs):
            captured["args"] = args
            return [{"ticker": "AAPL", "result": {"name": "Apple"},
                     "changes": []}], 0, ""

        return captured, fake_run_json

    def test_empty_symbols_use_configured_fallback(self):
        captured, fake = self._fake()
        with mock.patch.object(intel, "run_json", side_effect=fake):
            payload = intel.analyst(self.cfg, [])
        self.assertEqual(payload["tickers"], ["AAPL", "NVDA"])
        self.assertIn("AAPL", captured["args"])

    def test_crypto_symbols_fall_back_to_stocks(self):
        captured, fake = self._fake()
        with mock.patch.object(intel, "run_json", side_effect=fake):
            payload = intel.analyst(self.cfg, ["BTC-USD", "ETHUSDT"])
        self.assertEqual(payload["tickers"], ["AAPL", "NVDA"])

    def test_without_fallback_raises(self):
        self.cfg["extras"]["analyst_tickers"] = []
        with self.assertRaises(SkillError):
            intel.analyst(self.cfg, ["BTC-USD"])


if __name__ == "__main__":
    unittest.main()

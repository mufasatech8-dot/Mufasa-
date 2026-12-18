import unittest

from signal_engine.sessions import market_open, session_key
from tests.helpers import et_ms, utc_ms


class SessionTests(unittest.TestCase):
    def test_crypto_is_always_open(self):
        self.assertTrue(market_open("crypto", utc_ms(2026, 11, 7, 3, 0)))

    def test_stocks_regular_hours(self):
        self.assertTrue(market_open("stocks", et_ms(2026, 11, 5, 10, 0)))
        self.assertFalse(market_open("stocks", et_ms(2026, 11, 5, 9, 0)))
        self.assertFalse(market_open("stocks", et_ms(2026, 11, 5, 17, 0)))
        self.assertFalse(market_open("stocks", et_ms(2026, 11, 7, 10, 0)))

    def test_forex_week(self):
        self.assertTrue(market_open("forex", utc_ms(2026, 11, 6, 20, 0)))
        self.assertFalse(market_open("forex", utc_ms(2026, 11, 6, 22, 0)))
        self.assertFalse(market_open("forex", utc_ms(2026, 11, 7, 12, 0)))
        self.assertTrue(market_open("forex", utc_ms(2026, 11, 8, 22, 0)))

    def test_session_keys(self):
        self.assertEqual(session_key("crypto", utc_ms(2026, 11, 5, 0, 0)),
                         "2026-11-05")
        self.assertEqual(session_key("stocks", et_ms(2026, 11, 5, 23, 0)),
                         "2026-11-05")
        self.assertEqual(session_key("stocks", utc_ms(2026, 11, 6, 2, 0)),
                         "2026-11-05")


if __name__ == "__main__":
    unittest.main()

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from signal_engine.api import make_server
from signal_engine.config import load_config
from signal_engine.models import Candle, Signal
from signal_engine.store import get_signal, save_signal


def sample(symbol="BTCUSDT", created_at="2026-11-05T10:15:00Z"):
    signal = Signal(
        symbol=symbol, market="crypto", timeframe="15m",
        strategy="trend_breakout", entry=100.0, sl=95.0, tp1=107.5,
        tp2=112.5, confidence=72.0, created_at=created_at,
    )
    return signal.to_dict()


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = load_config()
        self.cfg["db_path"] = os.path.join(self.tmp.name, "signals.db")
        self.cfg["api"] = {"host": "127.0.0.1", "port": 0,
                           "api_key": "", "cors_origin": "*"}
        self.cfg["trading"] = dict(self.cfg["trading"],
                                   db_path=os.path.join(self.tmp.name, "paper.db"),
                                   auto={"enabled": True, "mode": "paper",
                                         "db_path": os.path.join(self.tmp.name, "auto.db")})
        self.first = sample("AAA", "2026-11-05T10:15:00Z")
        self.second = sample("BBB", "2026-11-05T10:30:00Z")
        save_signal(self.cfg["db_path"], self.first)
        save_signal(self.cfg["db_path"], self.second)
        self.servers = []
        self.server = self._start(self.cfg)

    def tearDown(self):
        for server, thread in self.servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.tmp.cleanup()

    def _start(self, cfg):
        server = make_server(cfg, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.servers.append((server, thread))
        return server

    def _url(self, path):
        return "http://127.0.0.1:%d%s" % (self.server.server_address[1], path)

    def _call(self, method, path, body=None, headers=None, server=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            self._url(path), data=data, method=method,
            headers=headers or {"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read()), dict(response.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read()), dict(exc.headers)

    def test_health_needs_no_key_and_has_cors(self):
        status, payload, headers = self._call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")

    def test_list_get_and_filter(self):
        status, payload, _ = self._call("GET", "/signals")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 2)

        status, payload, _ = self._call("GET", "/signals?market=forex")
        self.assertEqual(payload["count"], 0)

        status, payload, _ = self._call("GET", "/signals/" + self.first["id"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["symbol"], "AAA")

        status, payload, _ = self._call("GET", "/signals/000000000000")
        self.assertEqual(status, 404)

    def test_patch_status(self):
        status, payload, _ = self._call(
            "PATCH", "/signals/" + self.first["id"], {"status": "hit_tp1"})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "hit_tp1")
        self.assertEqual(get_signal(self.cfg["db_path"], self.first["id"])["status"],
                         "hit_tp1")

        status, _, _ = self._call("PATCH", "/signals/" + self.first["id"],
                                  {"status": "nonsense"})
        self.assertEqual(status, 400)

    def test_api_key_is_enforced(self):
        cfg = load_config()
        cfg["db_path"] = self.cfg["db_path"]
        cfg["api"] = {"host": "127.0.0.1", "port": 0,
                      "api_key": "secret", "cors_origin": ""}
        server = self._start(cfg)
        url = "http://127.0.0.1:%d/signals" % server.server_address[1]

        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(url, timeout=5)
        self.assertEqual(raised.exception.code, 401)

        request = urllib.request.Request(url, headers={"X-API-Key": "secret"})
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            payload = json.loads(response.read())
        self.assertEqual(payload["count"], 2)

    def test_post_scan_runs_as_a_job(self):
        fake = [dict(self.first, new=True)]
        with mock.patch("signal_engine.jobs.scan_configured", return_value=fake):
            status, payload, _ = self._call("POST", "/scan", {"lookback": 3})
            self.assertEqual(status, 202)
            self.assertIn(payload["state"], ("running", "done"))
            for _ in range(50):
                _, state, _ = self._call("GET", "/scan/status")
                if state["state"] != "running":
                    break
                time.sleep(0.02)
        self.assertEqual(state["state"], "done")
        self.assertEqual(state["count"], 1)
        self.assertEqual(state["new"], 1)

    def test_post_scan_rejects_bad_lookback(self):
        status, payload, _ = self._call("POST", "/scan", {"lookback": 0})
        self.assertEqual(status, 400)

    def test_trade_plan_and_paper_order(self):
        status, plan, _ = self._call("POST", "/trade/plan",
                                     {"signal_id": self.first["id"]})
        self.assertEqual(status, 200)
        self.assertGreater(plan["sizing"]["qty"], 0)

        status, payload, _ = self._call("POST", "/trade/order", {
            "signal_id": self.first["id"],
            "confirm": "PAPER",
            "mode": "paper",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "filled")

        # Unit tests must not depend on external market-data network latency.
        with mock.patch("signal_engine.extras.trading.live_price", return_value=0), \
             mock.patch("signal_engine.extras.trading.mark_prices", return_value={}):
            status, account, _ = self._call("GET", "/trade/account")
        self.assertEqual(status, 200)
        self.assertLess(account["cash"], account["start_cash"])
        self.assertEqual(account["positions"][0]["symbol"], "AAA")

        status, payload, _ = self._call("POST", "/trade/order", {
            "signal_id": self.first["id"], "confirm": "PAPER",
            "side": "sell", "qty": plan["sizing"]["qty"],
        })
        self.assertEqual(status, 200)
        self.assertEqual(len(self._call("GET", "/trade/account")[1]["positions"]), 0)

    def test_paper_order_needs_confirmation(self):
        status, payload, _ = self._call("POST", "/trade/order", {
            "signal_id": self.first["id"], "confirm": "haan"})
        self.assertEqual(status, 400)

    def test_live_trading_is_locked_by_default(self):
        status, payload, _ = self._call("POST", "/trade/order", {
            "signal_id": self.first["id"], "confirm": "LIVE", "mode": "live"})
        self.assertEqual(status, 403)
        self.assertIn("locked", payload["error"])

    def test_binance_live_is_locked_by_default(self):
        status, payload, _ = self._call("POST", "/trade/order", {
            "signal_id": self.first["id"], "confirm": "LIVE",
            "mode": "binance-live"})
        self.assertEqual(status, 403)
        self.assertIn("locked", payload["error"])

    def test_binance_status_is_exposed(self):
        status, payload, _ = self._call("GET", "/trade/status")
        self.assertEqual(status, 200)
        self.assertIn("binance_configured", payload)
        self.assertIn("binance-testnet", payload["modes"])
        self.assertFalse(payload["live_enabled"])

    def test_tp2_status_settles_the_paper_position(self):
        buy = self._call("POST", "/trade/order", {
            "signal_id": self.first["id"], "confirm": "PAPER",
            "mode": "paper", "qty": 1, "budget": 1000})[1]
        self.assertEqual(buy["status"], "filled")
        status, payload, _ = self._call(
            "PATCH", "/signals/%s" % self.first["id"], {"status": "hit_tp2"})
        self.assertEqual(status, 200)
        settled = payload.get("settled") or {}
        self.assertTrue(settled.get("auto_closed"))
        self.assertGreater(settled.get("pnl"), 0)
        account = self._call("GET", "/trade/account")[1]
        self.assertEqual(account["positions"], [])
        self.assertGreater(account["pnl"], 0)

    def test_auto_arm_guards_and_paper_reset_disarms(self):
        status, _, _ = self._call("POST", "/trade/auto/arm",
                                  {"confirm": "ARM", "mode": "paper"})
        self.assertEqual(status, 400)
        status, _, _ = self._call("POST", "/trade/auto/arm",
                                  {"confirm": "ARM LIVE", "mode": "binance-live"})
        self.assertEqual(status, 400)
        status, payload, _ = self._call("POST", "/trade/auto/arm", {
            "confirm": "ARM PAPER", "minutes": 60, "mode": "paper"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["armed"])
        status, _, _ = self._call("POST", "/trade/reset", {"confirm": "RESET"})
        self.assertEqual(status, 200)
        status, payload, _ = self._call("GET", "/trade/auto")
        self.assertEqual(status, 200)
        self.assertFalse(payload["armed"])

    def test_skills_endpoint_lists_eleven(self):
        status, payload, _ = self._call("GET", "/skills")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["skills"]), 11)
        self.assertTrue(all(skill["role"] for skill in payload["skills"]))

    def test_news_endpoint_returns_skill_payload(self):
        fake = {"items": [{"title": "hello"}], "count": 1, "new": 1}
        with mock.patch("signal_engine.api.intel.news", return_value=fake):
            status, payload, _ = self._call("GET", "/intel/news?symbols=AAPL")
        self.assertEqual(status, 200)
        self.assertEqual(payload["items"][0]["title"], "hello")

    def test_candles_endpoint_returns_ohlc(self):
        candle = Candle(ts=1762333200000, open=1.0, high=1.2, low=0.9,
                        close=1.1, volume=10.0)
        with mock.patch("signal_engine.api.load_candles",
                        return_value=([candle], "test")):
            status, payload, _ = self._call(
                "GET", "/candles?market=crypto&symbol=BTCUSDT&interval=15m")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["last"], 1.1)
        self.assertEqual(payload["candles"][0],
                         [1762333200000, 1.0, 1.2, 0.9, 1.1, 10.0])

    def test_candles_rejects_bad_market_and_interval(self):
        status, _, _ = self._call("GET", "/candles?market=nope&symbol=BTCUSDT")
        self.assertEqual(status, 400)
        status, _, _ = self._call(
            "GET", "/candles?market=crypto&symbol=BTCUSDT&interval=15x")
        self.assertEqual(status, 400)

    def test_coins_endpoint_reports_new_listings(self):
        with mock.patch("signal_engine.api.resolve_crypto_symbols",
                        return_value=(["BTCUSDT", "NEWUSDT"], {
                            "BTCUSDT": {"symbol": "BTCUSDT", "base": "BTC",
                                        "new_listing": False},
                            "NEWUSDT": {"symbol": "NEWUSDT", "base": "NEW",
                                        "new_listing": True},
                        }, {"source": "binance", "cached": False})):
            status, payload, _ = self._call("GET", "/coins?new=1")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["symbols"][0]["symbol"], "NEWUSDT")

    def test_bad_json_is_rejected(self):
        request = urllib.request.Request(
            self._url("/scan"), data=b"not json", method="POST",
            headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as raised:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(raised.exception.code, 400)


if __name__ == "__main__":
    unittest.main()

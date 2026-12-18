from __future__ import annotations

import hmac
import json
import re
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .data import load_candles
from .engine import market_spec, scan_configured
from .extras import alpaca, auto, binance, intel, paper, trading
from .extras.skills import SkillError, installed
from .extras.sizing import TradeError
from .models import MARKETS
from .store import expire_stale, get_signal, list_signals, update_status
from .universe import resolve_crypto_symbols

SKILL_ROLES = {
    "trader-news": "news + 8-K scan (server)",
    "trader-analyst": "SEC earnings facts (server)",
    "trader-pelosi": "Congress PTR filings (server)",
    "trader-budget": "position sizing rules (server)",
    "trader-risk": "risk limits (server)",
    "trader-broker": "order tickets + your yes (advisory, never places)",
    "trader-entry": "entry timing (advisory)",
    "trader-exit": "stop/target planner (advisory)",
    "trader-scanner": "stock chart scanner (advisory)",
    "trader-timemachine": "trade simulation (advisory)",
    "trader-alerts": "price alerts (advisory, Telegram built in)",
}

STATUSES = ("active", "hit_tp1", "hit_tp2", "hit_sl", "expired")
SIGNAL_ID = re.compile(r"^[0-9a-f]{12}$")


class BadRequest(ValueError):
    pass


def _json_bytes(payload) -> bytes:
    return json.dumps(payload, default=str).encode("utf-8")


def _csv(value: str) -> list:
    return [part.strip() for part in re.split(r"[,\s]+", value or "")
            if part.strip()]


def _flag(query, name: str) -> bool:
    return query.get(name, ["0"])[0].lower() in ("1", "true", "yes", "on")


def build_handler(cfg: dict, jobs=None):
    api_cfg = cfg.get("api") or {}
    api_key = str(api_cfg.get("api_key") or "")
    cors_origin = str(api_cfg.get("cors_origin") or "")

    class Handler(BaseHTTPRequestHandler):
        server_version = "signal-engine/0.2"

        def log_message(self, fmt, *args):
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            print("%s %s %s" % (stamp, self.address_string(), fmt % args),
                  file=sys.stderr, flush=True)

        def _headers(self, status: int, length: int = 0):
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(length))
            if cors_origin:
                self.send_header("Access-Control-Allow-Origin", cors_origin)
                self.send_header("Access-Control-Allow-Headers",
                                 "Content-Type, X-API-Key")
                self.send_header("Access-Control-Allow-Methods",
                                 "GET, POST, PATCH, OPTIONS")
            self.end_headers()

        def _send(self, status: int, payload):
            body = _json_bytes(payload)
            self._headers(status, len(body))
            if self.command != "HEAD":
                self.wfile.write(body)

        def _error(self, status: int, message: str):
            self._send(status, {"error": message})

        def _authorized(self) -> bool:
            if not api_key:
                return True
            provided = self.headers.get("X-API-Key", "")
            return hmac.compare_digest(provided, api_key)

        def _body(self) -> dict:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                raise BadRequest("invalid Content-Length")
            if length > 1_000_000:
                raise BadRequest("body too large")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise BadRequest("body must be JSON")
            if not isinstance(data, dict):
                raise BadRequest("body must be a JSON object")
            return data

        def _parts(self):
            split = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(split.query)
            return [part for part in split.path.split("/") if part], query

        def _guard(self) -> bool:
            if self._authorized():
                return True
            self._error(401, "invalid or missing X-API-Key")
            return False

        def do_OPTIONS(self):
            self._headers(204)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            parts, query = self._parts()
            if not parts or parts == ["health"]:
                self._send(200, {"status": "ok"})
                return
            if not self._guard():
                return

            if parts == ["signals"]:
                try:
                    limit = int(query.get("limit", ["50"])[0])
                except ValueError:
                    self._error(400, "limit must be a number")
                    return
                limit = max(1, min(limit, 500))
                market = query.get("market", [None])[0]
                status = query.get("status", [None])[0]
                if market and market not in MARKETS:
                    self._error(400, "unknown market")
                    return
                if status and status not in STATUSES:
                    self._error(400, "unknown status")
                    return
                undelivered = query.get("undelivered", ["0"])[0] in ("1", "true")
                expire_stale(cfg["db_path"],
                             (cfg.get("scan") or {}).get("max_age_minutes", 120))
                rows = list_signals(cfg["db_path"], limit=limit, status=status,
                                    market=market, undelivered=undelivered)
                self._send(200, {"signals": rows, "count": len(rows)})
                return

            if len(parts) == 2 and parts[0] == "signals":
                signal_id = parts[1]
                if not SIGNAL_ID.match(signal_id):
                    self._error(404, "signal not found")
                    return
                row = get_signal(cfg["db_path"], signal_id)
                if not row:
                    self._error(404, "signal not found")
                    return
                self._send(200, row)
                return

            if parts == ["markets"]:
                self._send(200, {"markets": list(MARKETS),
                                 "timeframes": (cfg.get("scan") or {}).get("markets", {})})
                return

            if parts == ["candles"]:
                market = (query.get("market", ["crypto"])[0] or "crypto").lower()
                symbol = (query.get("symbol", [""])[0] or "").strip().upper()
                interval = (query.get("interval", [""])[0] or "").strip().lower()
                if market not in MARKETS:
                    self._error(400, "unknown market")
                    return
                if not re.match(r"^[A-Z0-9._-]{2,20}$", symbol):
                    self._error(400, "symbol chahiye, e.g. BTCUSDT")
                    return
                if not interval:
                    interval = (market_spec(cfg, market).get("timeframe")
                                or "15m")
                if not re.match(r"^[0-9]{1,3}[mhdw]$", interval):
                    self._error(400, "interval invalid, e.g. 1m, 15m, 1h, 1d")
                    return
                try:
                    limit = int(query.get("limit", ["160"])[0])
                except ValueError:
                    self._error(400, "limit must be a number")
                    return
                limit = max(20, min(limit, 500))
                try:
                    candles, source = load_candles(
                        market, symbol, interval, limit, cfg["cache_dir"])
                except Exception as exc:
                    self._error(502, "candles failed: %s" % exc)
                    return
                rows = [[c.ts, c.open, c.high, c.low, c.close, c.volume]
                        for c in candles]
                self._send(200, {
                    "symbol": symbol,
                    "market": market,
                    "interval": interval,
                    "count": len(rows),
                    "last": rows[-1][4] if rows else None,
                    "source": source,
                    "candles": rows,
                })
                return

            if parts == ["scan", "status"]:
                if jobs is None:
                    self._error(404, "not found")
                    return
                self._send(200, jobs.snapshot())
                return

            if parts == ["coins"]:
                spec = market_spec(cfg, "crypto")
                offline = query.get("offline", ["0"])[0] in ("1", "true")
                try:
                    symbols, meta, doc = resolve_crypto_symbols(
                        spec, cfg["cache_dir"], offline=offline)
                except Exception as exc:
                    self._error(502, "universe failed: %s" % exc)
                    return
                rows = [meta[symbol] for symbol in symbols]
                text = (query.get("q", [""])[0] or "").strip().upper()
                if text:
                    rows = [row for row in rows
                            if text in row["symbol"] or text in row.get("base", "")]
                if query.get("new", ["0"])[0] in ("1", "true"):
                    rows = [row for row in rows if row.get("new_listing")]
                try:
                    limit = int(query.get("limit", ["500"])[0])
                except ValueError:
                    self._error(400, "limit must be a number")
                    return
                self._send(200, {
                    "count": len(rows),
                    "total": len(symbols),
                    "new_count": sum(1 for row in rows if row.get("new_listing")),
                    "source": (doc or {}).get("source", "config"),
                    "cached": (doc or {}).get("cached", False),
                    "age_seconds": (doc or {}).get("age_seconds"),
                    "error": (doc or {}).get("error"),
                    "symbols": rows[:max(1, min(limit, 2000))],
                })
                return

            if parts == ["intel", "news"]:
                symbols = _csv(query.get("symbols", [""])[0])
                try:
                    payload = intel.news(
                        cfg, symbols,
                        hours=int(query.get("hours", ["48"])[0] or 48),
                        include_seen=_flag(query, "all"),
                        force=_flag(query, "refresh"),
                    )
                except (ValueError, SkillError) as exc:
                    self._error(502, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["intel", "analyst"]:
                symbols = _csv(query.get("symbols", [""])[0])
                if not symbols:
                    rows = list_signals(cfg["db_path"], limit=12,
                                        status="active", market="stocks")
                    symbols = [row["symbol"] for row in rows]
                try:
                    payload = intel.analyst(
                        cfg, symbols,
                        quarters=int(query.get("quarters", ["6"])[0] or 6),
                        force=_flag(query, "refresh"),
                    )
                except (ValueError, SkillError) as exc:
                    self._error(502, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["intel", "pelosi"]:
                try:
                    payload = intel.pelosi(
                        cfg,
                        year=int(query.get("year", ["0"])[0] or 0) or None,
                        limit=int(query.get("limit", ["40"])[0] or 40),
                        force=_flag(query, "refresh"),
                    )
                except (ValueError, SkillError) as exc:
                    self._error(502, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["trade", "account"]:
                try:
                    payload = trading.account(
                        cfg, query.get("broker", ["paper"])[0])
                except (TradeError, alpaca.BrokerError,
                        binance.BinanceError) as exc:
                    self._error(400, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["trade", "backups"]:
                self._send(200, {"backups": paper.backups(cfg)})
                return

            if parts == ["trade", "status"]:
                self._send(200, trading.status(cfg))
                return

            if parts == ["trade", "auto"]:
                self._send(200, auto.status(cfg))
                return

            if parts == ["trade", "auto", "events"]:
                try:
                    limit = int(query.get("limit", ["50"])[0])
                except ValueError:
                    limit = 50
                limit = max(1, min(limit, 200))
                self._send(200, auto.events(cfg, limit))
                return

            if parts == ["skills"]:
                found = installed()
                self._send(200, {"skills": [
                    {"name": name, "installed": found.get(name, False),
                     "role": SKILL_ROLES.get(name, "")}
                    for name in SKILL_ROLES
                ]})
                return

            self._error(404, "not found")

        def do_POST(self):
            parts, _ = self._parts()
            if not self._guard():
                return
            if parts not in (["scan"], ["trade", "plan"], ["trade", "order"],
                             ["trade", "reset"], ["trade", "restore"],
                             ["trade", "auto", "arm"],
                             ["trade", "auto", "disarm"],
                             ["trade", "auto", "flatten"]):
                self._error(404, "not found")
                return
            try:
                body = self._body()
            except BadRequest as exc:
                self._error(400, str(exc))
                return

            if parts == ["trade", "plan"]:
                try:
                    payload = trading.plan(
                        cfg, body.get("signal_id"), body.get("budget"))
                except TradeError as exc:
                    self._error(400, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["trade", "order"]:
                try:
                    payload = trading.order(
                        cfg,
                        body.get("signal_id"),
                        qty=body.get("qty"),
                        confirm=str(body.get("confirm") or ""),
                        mode=str(body.get("mode") or "paper"),
                        side=str(body.get("side") or "buy"),
                        budget=body.get("budget"),
                    )
                except trading.LiveLocked as exc:
                    self._error(403, str(exc))
                    return
                except TradeError as exc:
                    self._error(400, str(exc))
                    return
                except alpaca.BrokerError as exc:
                    self._error(502, str(exc))
                    return
                except binance.BinanceError as exc:
                    self._error(502, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["trade", "reset"]:
                if str(body.get("confirm") or "").strip().upper() != "RESET":
                    self._error(400, "reset ke liye confirm: RESET likhein")
                    return
                auto.disarm(cfg, "paper reset")
                auto.abandon(cfg)
                self._send(200, paper.reset(cfg))
                return

            if parts == ["trade", "restore"]:
                if str(body.get("confirm") or "").strip().upper() != "RESTORE":
                    self._error(400, "restore ke liye confirm: RESTORE likhein")
                    return
                try:
                    result = paper.restore(cfg, str(body.get("backup") or ""))
                except TradeError as exc:
                    self._error(400, str(exc))
                    return
                auto.disarm(cfg, "paper restore")
                auto.abandon(cfg, "paper account restore")
                result["account"] = paper.state(cfg)
                self._send(200, result)
                return

            if parts == ["trade", "auto", "arm"]:
                try:
                    payload = auto.arm(
                        cfg, body.get("minutes"),
                        str(body.get("confirm") or ""),
                        mode=str(body.get("mode") or "paper"))
                except TradeError as exc:
                    self._error(400, str(exc))
                    return
                self._send(200, payload)
                return

            if parts == ["trade", "auto", "disarm"]:
                if str(body.get("confirm") or "").strip().upper() != "DISARM":
                    self._error(400, "disarm ke liye confirm: DISARM likhein")
                    return
                self._send(200, auto.disarm(cfg, "api se disarm"))
                return

            if parts == ["trade", "auto", "flatten"]:
                if str(body.get("confirm") or "").strip().upper() != "FLATTEN":
                    self._error(400, "flatten ke liye confirm: FLATTEN likhein")
                    return
                result = auto.flatten(cfg, "manual flatten")
                result["state"] = auto.disarm(cfg, "flatten ke baad")
                self._send(200, result)
                return

            lookback = body.get("lookback")
            if lookback is not None:
                if not isinstance(lookback, int) or not 1 <= lookback <= 500:
                    self._error(400, "lookback must be an integer 1-500")
                    return
            offline = bool(body.get("offline", False))
            if jobs is not None:
                self._send(202, jobs.start(lookback=lookback, offline=offline))
                return
            try:
                signals = scan_configured(cfg, lookback_bars=lookback,
                                          offline=offline)
            except Exception as exc:
                self._error(502, "scan failed: %s" % exc)
                return
            self._send(200, {"signals": signals,
                             "count": len(signals),
                             "new": sum(1 for item in signals if item.get("new"))})

        def do_PATCH(self):
            parts, _ = self._parts()
            if not self._guard():
                return
            if not (len(parts) == 2 and parts[0] == "signals"):
                self._error(404, "not found")
                return
            signal_id = parts[1]
            if not SIGNAL_ID.match(signal_id):
                self._error(404, "signal not found")
                return
            try:
                body = self._body()
            except BadRequest as exc:
                self._error(400, str(exc))
                return
            status = body.get("status")
            if status not in STATUSES:
                self._error(400, "status must be one of %s" % ", ".join(STATUSES))
                return
            if not update_status(cfg["db_path"], signal_id, status):
                self._error(404, "signal not found")
                return
            row = get_signal(cfg["db_path"], signal_id)
            settled = trading.settle(cfg, row, status)
            if settled:
                row["settled"] = settled
            self._send(200, row)

    return Handler


def make_server(cfg: dict, host: str = None, port: int = None):
    from .jobs import ScanManager

    api_cfg = cfg.get("api") or {}
    host = host or api_cfg.get("host") or "127.0.0.1"
    port = int(port if port is not None else api_cfg.get("port", 8765))
    jobs = ScanManager(cfg)
    server = ThreadingHTTPServer((host, port), build_handler(cfg, jobs=jobs))
    server.daemon_threads = True
    server.scan_manager = jobs
    return server


def serve(cfg: dict, host: str = None, port: int = None, out=print) -> None:
    server = make_server(cfg, host=host, port=port)
    address, actual_port = server.server_address[:2]
    api_key = str((cfg.get("api") or {}).get("api_key") or "")
    out("signal API on http://%s:%d" % (address, actual_port))
    if address not in ("127.0.0.1", "localhost", "::1") and not api_key:
        out("warning: API is reachable from the network but no api_key is set")
    auto_cfg = (cfg.get("trading") or {}).get("auto") or {}
    if auto_cfg.get("enabled"):
        auto.start(cfg)
        out("auto demo: executor chal raha hai (mode %s, arm hone tak idle)"
            % (auto_cfg.get("mode") or "paper"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

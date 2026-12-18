from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from .sizing import TradeError

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"


class BrokerError(RuntimeError):
    pass


def api_key() -> str:
    return (os.environ.get("ALPACA_API_KEY") or "").strip()


def secret_key() -> str:
    return (os.environ.get("ALPACA_SECRET_KEY") or "").strip()


def configured() -> bool:
    return bool(api_key() and secret_key())


def live_allowed() -> bool:
    return (os.environ.get("ALLOW_LIVE_TRADING") or "").strip() == "1"


def _base(paper: bool) -> str:
    override = (os.environ.get("ALPACA_BASE_URL") or "").strip().rstrip("/")
    return override or (PAPER_URL if paper else LIVE_URL)


def broker_symbol(symbol: str) -> str:
    clean = str(symbol or "").upper().replace("-", "").replace("/", "")
    if clean.endswith("USDT"):
        return clean[:-4] + "/USD"
    if clean.endswith("USD") and len(clean) > 3:
        return clean[:-3] + "/USD"
    return clean


def build_order(symbol: str, qty: float, side: str, sl=None, tp1=None) -> dict:
    if qty <= 0:
        raise TradeError("qty zero hai")
    side = (side or "buy").lower()
    ticker = broker_symbol(symbol)
    order = {
        "symbol": ticker,
        "qty": ("%.8f" % qty).rstrip("0").rstrip("."),
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }
    if side == "buy" and sl and tp1 and "/" not in ticker:
        order["order_class"] = "bracket"
        order["take_profit"] = {"limit_price": round(float(tp1), 2)}
        order["stop_loss"] = {"stop_price": round(float(sl), 2)}
    return order


def _request(method: str, path: str, body: dict = None, paper: bool = True,
             timeout: int = 25):
    if not configured():
        raise BrokerError(
            "Alpaca keys server par set nahi hain "
            "(ALPACA_API_KEY / ALPACA_SECRET_KEY)")
    url = _base(paper) + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={
        "APCA-API-KEY-ID": api_key(),
        "APCA-API-SECRET-KEY": secret_key(),
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8"))
        except (ValueError, OSError):
            detail = {}
        raise BrokerError("Alpaca %s: %s" % (
            exc.code, detail.get("message") or exc.reason))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise BrokerError("Alpaca connect nahi hua: %s" % exc)


def submit(signal: dict, qty: float, side: str = "buy",
           paper: bool = True) -> dict:
    order = build_order(signal.get("symbol"), qty, side,
                        signal.get("sl"), signal.get("tp1"))
    return _request("POST", "/v2/orders", order, paper=paper)


def account(paper: bool = True) -> dict:
    return _request("GET", "/v2/account", paper=paper)


def positions(paper: bool = True) -> list:
    return _request("GET", "/v2/positions", paper=paper)

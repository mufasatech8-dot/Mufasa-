from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, ROUND_DOWN

from .sizing import TradeError

LIVE_URL = "https://api.binance.com"
TESTNET_URL = "https://testnet.binance.vision"
FUTURES_URL = "https://fapi.binance.com"

_FILTERS = {}


class BinanceError(RuntimeError):
    pass


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def testnet_mode() -> bool:
    return _env("BINANCE_TESTNET") == "1"


def api_key(testnet: bool = False) -> str:
    if testnet:
        return _env("BINANCE_TESTNET_API_KEY") or _env("BINANCE_API_KEY")
    return _env("BINANCE_API_KEY")


def secret_key(testnet: bool = False) -> str:
    if testnet:
        return _env("BINANCE_TESTNET_API_SECRET") or _env("BINANCE_API_SECRET")
    return _env("BINANCE_API_SECRET")


def configured(testnet: bool = False) -> bool:
    return bool(api_key(testnet) and secret_key(testnet))


def live_allowed() -> bool:
    return _env("ALLOW_LIVE_TRADING") == "1"


def _base(testnet: bool) -> str:
    override = _env("BINANCE_BASE_URL").rstrip("/")
    if override:
        return override
    return TESTNET_URL if testnet else LIVE_URL


def _num(value) -> str:
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _floor(value: float, step: float) -> float:
    if step <= 0:
        return float(value)
    units = (Decimal(str(value)) / Decimal(str(step))).to_integral_value(
        rounding=ROUND_DOWN)
    return float(units * Decimal(str(step)))


def _request(method: str, path: str, params: dict = None, testnet: bool = False,
             signed: bool = False, timeout: int = 25) -> dict:
    params = dict(params or {})
    headers = {"Accept": "application/json"}
    if signed:
        key = api_key(testnet)
        secret = secret_key(testnet)
        if not key or not secret:
            raise BinanceError(
                "Binance API keys set nahi hain (BINANCE_API_KEY / "
                "BINANCE_API_SECRET server env mein hon)")
        params["timestamp"] = int(time.time() * 1000)
        params.setdefault("recvWindow", 5000)
        query = urllib.parse.urlencode(params)
        signature = hmac.new(secret.encode(), query.encode(),
                             hashlib.sha256).hexdigest()
        payload = query + "&signature=" + signature
        headers["X-MBX-APIKEY"] = key
    else:
        payload = urllib.parse.urlencode(params)

    url = _base(testnet) + path
    data = None
    if method in ("GET", "DELETE"):
        if payload:
            url = url + "?" + payload
    else:
        data = payload.encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    request = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(raw)
        except ValueError:
            detail = {}
        code = detail.get("code")
        message = detail.get("msg") or exc.reason
        hint = ""
        if code == -2015:
            hint = (" — key par 'Enable Spot & Margin Trading' ON karein "
                    "aur IP whitelist check karein")
        elif code == -1021:
            hint = " — laptop ki clock time check karein"
        elif code == -2010:
            hint = " — balance kam hai"
        elif code == -1013:
            hint = " — order filters (min qty / min notional) ke andar nahi"
        raise BinanceError("Binance %s: %s%s%s" % (
            exc.code, message, " (code %s)" % code if code else "", hint))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise BinanceError("Binance connect nahi hua: %s" % exc)


def exchange_symbol(symbol: str, testnet: bool = False,
                    refresh: bool = False) -> dict:
    ticker = str(symbol or "").strip().upper()
    if not ticker:
        raise BinanceError("symbol khali hai")
    key = (ticker, testnet)
    if not refresh and key in _FILTERS:
        return _FILTERS[key]
    data = _request("GET", "/api/v3/exchangeInfo", {"symbol": ticker},
                    testnet=testnet)
    rows = data.get("symbols") or []
    if not rows:
        raise BinanceError("%s Binance par nahi mila" % ticker)
    row = rows[0]
    info = {
        "symbol": row.get("symbol"),
        "status": row.get("status"),
        "base": row.get("baseAsset"),
        "quote": row.get("quoteAsset"),
        "step": 0.0, "min_qty": 0.0, "max_qty": 0.0,
        "tick": 0.0, "min_notional": 0.0,
    }
    market_step = 0.0
    market_min = 0.0
    for item in row.get("filters") or []:
        kind = item.get("filterType")
        if kind == "LOT_SIZE":
            info["step"] = float(item.get("stepSize") or 0)
            info["min_qty"] = float(item.get("minQty") or 0)
            info["max_qty"] = float(item.get("maxQty") or 0)
        elif kind == "MARKET_LOT_SIZE":
            market_step = float(item.get("stepSize") or 0)
            market_min = float(item.get("minQty") or 0)
        elif kind == "PRICE_FILTER":
            info["tick"] = float(item.get("tickSize") or 0)
        elif kind == "NOTIONAL":
            info["min_notional"] = float(item.get("minNotional") or 0)
    # Binance sends 0 in MARKET_LOT_SIZE for many symbols; that is a "no
    # override", not a real step, so fall back to LOT_SIZE.
    if market_step > 0:
        info["step"] = market_step
    if market_min > 0:
        info["min_qty"] = max(info["min_qty"], market_min)
    if row.get("status") and row["status"] != "TRADING":
        raise BinanceError("%s abhi trading ke liye band hai (%s)" % (
            ticker, row["status"]))
    _FILTERS[key] = info
    return info


def check_qty(symbol: str, qty: float, price: float,
              testnet: bool = False) -> dict:
    info = exchange_symbol(symbol, testnet=testnet)
    qty = _floor(float(qty or 0), info["step"])
    if qty <= 0:
        raise TradeError("%s ke liye qty zero ho gayi (step %s)" % (
            info["symbol"], _num(info["step"])))
    if info["min_qty"] and qty < info["min_qty"]:
        raise TradeError("%s ki minimum qty %s hai, %s bhej rahe the" % (
            info["symbol"], _num(info["min_qty"]), _num(qty)))
    if info["max_qty"] and qty > info["max_qty"]:
        raise TradeError("%s ki maximum qty %s hai" % (
            info["symbol"], _num(info["max_qty"])))
    notional = float(qty) * float(price or 0)
    if info["min_notional"] and notional < info["min_notional"]:
        raise TradeError(
            "%s ka order $%.2f hai, minimum $%s chahiye (budget barhayein)"
            % (info["symbol"], notional, _num(info["min_notional"])))
    return {"info": info, "qty": qty, "notional": round(notional, 8)}


def build_order(symbol: str, qty: float, side: str = "buy",
                testnet: bool = False) -> dict:
    side = (side or "buy").strip().lower()
    if side not in ("buy", "sell"):
        raise TradeError("side buy ya sell honi chahiye")
    info = exchange_symbol(symbol, testnet=testnet)
    step_qty = _floor(float(qty or 0), info["step"])
    if step_qty <= 0:
        raise TradeError("qty zero hai")
    return {
        "symbol": info["symbol"],
        "side": side.upper(),
        "type": "MARKET",
        "quantity": _num(step_qty),
    }


def build_protection(symbol: str, qty: float, sl: float, tp: float,
                     testnet: bool = False) -> dict:
    info = exchange_symbol(symbol, testnet=testnet)
    sl = float(sl or 0)
    tp = float(tp or 0)
    if sl <= 0 or tp <= 0:
        raise TradeError("stop aur target dono chahiye")
    if tp <= sl:
        raise TradeError("target stop se ooper hona chahiye")
    stop_price = _floor(sl, info["tick"])
    limit_price = _floor(tp, info["tick"])
    stop_limit = _floor(sl * 0.995, info["tick"])
    if stop_limit <= 0 or stop_limit >= stop_price:
        stop_limit = _floor(stop_price * 0.995, info["tick"])
    if stop_limit <= 0:
        raise TradeError("stop price itna chhota hai ke tick par zero ho gaya")
    return {
        "symbol": info["symbol"],
        "side": "SELL",
        "quantity": _num(_floor(qty, info["step"])),
        "price": _num(limit_price),
        "stopPrice": _num(stop_price),
        "stopLimitPrice": _num(stop_limit),
        "stopLimitTimeInForce": "GTC",
    }


def market_order(symbol: str, qty: float, side: str = "buy",
                 testnet: bool = False) -> dict:
    order = build_order(symbol, qty, side=side, testnet=testnet)
    return _request("POST", "/api/v3/order", order, testnet=testnet,
                    signed=True)


def protect(symbol: str, qty: float, sl: float, tp: float,
            testnet: bool = False) -> dict:
    oco = build_protection(symbol, qty, sl, tp, testnet=testnet)
    return _request("POST", "/api/v3/order/oco", oco, testnet=testnet,
                    signed=True)


def submit(signal: dict, qty: float, side: str = "buy",
           testnet: bool = False, protect_with: bool = True) -> dict:
    symbol = signal.get("symbol")
    if not symbol:
        raise TradeError("signal mein symbol nahi hai")
    price = float(signal.get("entry") or 0)
    checked = check_qty(symbol, qty, price, testnet=testnet)
    order = market_order(symbol, checked["qty"], side=side, testnet=testnet)
    result = {
        "broker": "binance-testnet" if testnet else "binance-live",
        "symbol": checked["info"]["symbol"],
        "side": (side or "buy").lower(),
        "qty": checked["qty"],
        "notional": checked["notional"],
        "order": order,
    }
    if (protect_with and (side or "buy").lower() == "buy"
            and signal.get("sl") and signal.get("tp1")):
        filled = float(order.get("executedQty") or 0)
        if filled > 0:
            try:
                result["protection"] = protect(
                    checked["info"]["symbol"], filled,
                    signal.get("sl"), signal.get("tp1"), testnet=testnet)
            except (BinanceError, TradeError) as exc:
                result["protection_error"] = str(exc)
    return result


def account(testnet: bool = False) -> dict:
    return _request("GET", "/api/v3/account", testnet=testnet, signed=True)


def positions(testnet: bool = False) -> list:
    data = account(testnet=testnet)
    rows = []
    for balance in data.get("balances") or []:
        free = float(balance.get("free") or 0)
        locked = float(balance.get("locked") or 0)
        if free or locked:
            rows.append({"asset": balance.get("asset"), "free": free,
                         "locked": locked, "qty": round(free + locked, 12)})
    rows.sort(key=lambda row: row["qty"], reverse=True)
    return rows


def open_orders(symbol: str = "", testnet: bool = False) -> list:
    params = {"symbol": str(symbol).upper()} if symbol else {}
    return _request("GET", "/api/v3/openOrders", params, testnet=testnet,
                    signed=True)


def _futures_json(path: str, params: dict, timeout: int = 6) -> dict:
    url = FUTURES_URL + path + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise BinanceError("futures %s: HTTP %d" % (path, exc.code))
    except (urllib.error.URLError, OSError) as exc:
        raise BinanceError("futures %s: %s" % (path, exc))
    return json.loads(raw) if raw else {}


def price(symbol: str, testnet: bool = False, timeout: int = 6) -> float:
    try:
        data = _request("GET", "/api/v3/ticker/price",
                        {"symbol": str(symbol).upper()}, testnet=testnet,
                        timeout=timeout)
    except BinanceError:
        # Futures-only symbols have no spot ticker.
        data = _futures_json("/fapi/v1/ticker/price",
                             {"symbol": str(symbol).upper()},
                             timeout=timeout)
    return float(data.get("price") or 0)

from __future__ import annotations

import time

from ..store import get_signal, list_signals
from . import alpaca, binance, paper
from .sizing import TradeError, size_signal

CONFIRM = {
    "paper": "PAPER",
    "alpaca-paper": "PAPER",
    "live": "LIVE",
    "binance-testnet": "TESTNET",
    "binance-live": "LIVE",
}

SETTLE_PRICES = {"hit_tp1": "tp1", "hit_tp2": "tp2", "hit_sl": "sl"}


class LiveLocked(TradeError):
    pass


def _signal(cfg: dict, signal_id: str) -> dict:
    row = get_signal(cfg["db_path"], str(signal_id or ""))
    if not row:
        raise TradeError("signal nahi mila")
    return row


_PRICES = {}


def live_price(symbol: str, market: str) -> float:
    if str(market or "").lower() != "crypto":
        return 0.0
    key = str(symbol or "").upper()
    hit = _PRICES.get(key)
    if hit and time.time() - hit[1] < 15:
        return hit[0]
    try:
        value = binance.price(key)
    except Exception:
        return 0.0
    if value > 0:
        _PRICES[key] = (value, time.time())
        return value
    return 0.0


def mark_prices(cfg: dict, symbols) -> dict:
    wanted = {str(item).upper() for item in symbols}
    prices = {}
    for row in list_signals(cfg["db_path"], limit=500):
        if row["symbol"] in wanted and row["symbol"] not in prices:
            prices[row["symbol"]] = row["entry"]
    return prices


def settle(cfg: dict, signal: dict, status: str) -> dict:
    """Close the open paper position when a signal is marked tp/sl hit."""
    field = SETTLE_PRICES.get(str(status or ""))
    if not field:
        return None
    price = float(signal.get(field) or signal.get("entry") or 0)
    if price <= 0:
        return None
    position = next(
        (row for row in paper.state(cfg)["positions"]
         if row.get("signal_id") == signal.get("id")), None)
    if not position:
        return None
    try:
        order = paper.place(cfg, signal, position["qty"], price=price,
                            side="sell", mode="auto",
                            note="signal %s" % status)
    except TradeError:
        return None
    return {"auto_closed": True, "exit": price, "status": status,
            "pnl": order.get("pnl"), "order": order}


def plan(cfg: dict, signal_id: str, budget: float = None) -> dict:
    row = _signal(cfg, signal_id)
    try:
        cash = paper.cash(cfg)
    except Exception:
        cash = None
    sizing = size_signal(row, cfg, cash=cash, budget=budget)
    return {"signal": row, "sizing": sizing, "cash": cash,
            "mark": "signal entry (paper estimate)"}


def order(cfg: dict, signal_id: str, qty: float = None, confirm: str = "",
          mode: str = "paper", side: str = "buy",
          budget: float = None) -> dict:
    mode = (mode or "paper").strip().lower()
    if mode not in CONFIRM:
        raise TradeError(
            "mode paper, alpaca-paper, binance-testnet, binance-live ya live "
            "hona chahiye")
    expected = CONFIRM[mode]
    if (confirm or "").strip().upper() != expected:
        raise TradeError("confirmation ke liye %s likhein" % expected)

    row = _signal(cfg, signal_id)
    if qty is None:
        try:
            cash = paper.cash(cfg)
        except Exception:
            cash = None
        qty = size_signal(row, cfg, cash=cash, budget=budget)["qty"]
    qty = float(qty)
    if qty <= 0:
        raise TradeError("qty zero hai")

    if mode == "paper":
        return paper.place(cfg, row, qty, side=side, mode="paper",
                           note="mobile confirm")

    if mode == "alpaca-paper":
        result = alpaca.submit(row, qty, side=side, paper=True)
        return {"broker": "alpaca-paper", "order": result,
                "symbol": row["symbol"], "qty": qty}

    if mode == "binance-testnet":
        if not binance.configured(True):
            raise TradeError(
                "Binance testnet keys set nahi hain "
                "(BINANCE_TESTNET_API_KEY / BINANCE_TESTNET_API_SECRET)")
        result = binance.submit(row, qty, side=side, testnet=True)
        result["warning"] = "testnet order — asli paisa nahi laga"
        return result

    if mode == "binance-live":
        rules = cfg.get("trading") or {}
        if not rules.get("allow_live"):
            raise LiveLocked(
                "live trading locked hai: config mein trading.allow_live=true "
                "chahiye")
        if not binance.live_allowed():
            raise LiveLocked(
                "live trading locked hai: env ALLOW_LIVE_TRADING=1 set nahi")
        if not binance.configured(False):
            raise LiveLocked("live trading locked hai: Binance keys set nahi")
        result = binance.submit(row, qty, side=side, testnet=False)
        result["warning"] = "LIVE order bheja gaya hai — asli paisa laga"
        return result

    rules = cfg.get("trading") or {}
    if not rules.get("allow_live"):
        raise LiveLocked(
            "live trading locked hai: config mein trading.allow_live=true aur "
            "server env ALLOW_LIVE_TRADING=1 dono chahiye")
    if not alpaca.live_allowed():
        raise LiveLocked("live trading locked hai: ALLOW_LIVE_TRADING=1 set nahi")
    result = alpaca.submit(row, qty, side=side, paper=False)
    return {"broker": "alpaca-live", "order": result,
            "symbol": row["symbol"], "qty": qty,
            "warning": "LIVE order bheja gaya hai"}


def account(cfg: dict, broker: str = "paper") -> dict:
    broker = (broker or "paper").strip().lower()
    if broker == "paper":
        state = paper.state(cfg)
        marks = {}
        for row in state["positions"]:
            value = live_price(row["symbol"], row.get("market"))
            if value > 0:
                marks[row["symbol"]] = value
        if marks:
            state = paper.state(cfg, prices=marks)
            state["marked_live"] = sorted(marks)
        else:
            symbols = [row["symbol"] for row in state["positions"]]
            state["marks"] = mark_prices(cfg, symbols)
        return state
    if broker in ("alpaca", "alpaca-paper"):
        return {"broker": "alpaca-paper", "account": alpaca.account(True),
                "positions": alpaca.positions(True)}
    if broker == "alpaca-live":
        if not alpaca.live_allowed():
            raise TradeError("live account locked hai")
        return {"broker": "alpaca-live", "account": alpaca.account(False),
                "positions": alpaca.positions(False)}
    if broker == "binance-testnet":
        return {"broker": "binance-testnet",
                "account": binance.account(True),
                "positions": binance.positions(True)}
    if broker == "binance-live":
        if not binance.live_allowed():
            raise TradeError("live account locked hai (ALLOW_LIVE_TRADING=1)")
        if not (cfg.get("trading") or {}).get("allow_live"):
            raise TradeError("live account locked hai (trading.allow_live)")
        return {"broker": "binance-live",
                "account": binance.account(False),
                "positions": binance.positions(False)}
    raise TradeError("unknown broker")


def status(cfg: dict) -> dict:
    rules = cfg.get("trading") or {}
    allow_live = bool(rules.get("allow_live"))
    env_live = alpaca.live_allowed()
    alpaca_ready = allow_live and env_live and alpaca.configured()
    binance_ready = allow_live and env_live and binance.configured(False)
    brokers = []
    if alpaca_ready:
        brokers.append("alpaca-live")
    if binance_ready:
        brokers.append("binance-live")
    return {
        "paper": paper.state(cfg),
        "alpaca_configured": alpaca.configured(),
        "binance_configured": binance.configured(False),
        "binance_testnet_configured": binance.configured(True),
        "live_enabled": bool(brokers),
        "live_brokers": brokers,
        "rules": {key: rules.get(key) for key in (
            "budget", "max_loss_per_trade_usd", "max_position_pct",
            "max_order_usd", "cash_buffer_pct")},
        "modes": ["paper", "alpaca-paper", "binance-testnet", "binance-live",
                  "live"],
    }

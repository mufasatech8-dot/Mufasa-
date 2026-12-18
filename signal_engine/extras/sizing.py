from __future__ import annotations

import math


class TradeError(ValueError):
    pass


def _round_qty(qty: float, price: float) -> float:
    if price >= 1000:
        decimals = 6
    elif price >= 1:
        decimals = 4
    else:
        decimals = 2
    factor = 10 ** decimals
    return math.floor(max(0.0, qty) * factor) / factor


def size_signal(signal: dict, cfg: dict, cash: float = None,
                budget: float = None) -> dict:
    """Risk-first position size for any market (fractional sizes allowed)."""
    rules = cfg.get("trading") or {}
    budget = float(budget if budget is not None else (rules.get("budget") or 0))
    if budget <= 0:
        raise TradeError("budget set nahi hai (trading.budget)")

    entry = float(signal.get("entry") or 0)
    stop = float(signal.get("sl") or 0)
    target = float(signal.get("tp1") or 0)
    if entry <= 0 or stop <= 0 or stop >= entry:
        raise TradeError("signal ke entry/stop theek nahi hain")
    risk_per_unit = entry - stop

    max_loss = float(rules.get("max_loss_per_trade_usd") or budget * 0.02)
    max_loss = min(max_loss, budget * 0.1)
    position_pct = float(rules.get("max_position_pct") or 50.0)
    max_order = float(rules.get("max_order_usd") or budget)
    buffer_pct = float(rules.get("cash_buffer_pct") or 0)
    cash_available = (float(cash) if cash is not None else budget)
    cash_available = max(0.0, cash_available - budget * buffer_pct / 100.0)

    limits = [
        ("max loss", max_loss / risk_per_unit,
         "$%.2f max loss / $%.4f risk per unit" % (max_loss, risk_per_unit)),
        ("position cap", budget * position_pct / 100.0 / entry,
         "%.0f%% of $%.2f budget" % (position_pct, budget)),
        ("max order", max_order / entry, "$%.2f max order" % max_order),
        ("cash", cash_available / entry, "$%.2f cash available" % cash_available),
    ]
    qty, bound_by = min(((q, name) for name, q, _ in limits),
                        key=lambda pair: pair[0])
    qty = _round_qty(qty, entry)
    if qty <= 0:
        raise TradeError("is budget se ek unit bhi nahi aata; budget barhayein")

    cost = qty * entry
    risk_usd = qty * risk_per_unit
    reward_usd = qty * max(0.0, target - entry)
    return {
        "symbol": signal.get("symbol"),
        "market": signal.get("market"),
        "side": "buy",
        "qty": qty,
        "entry": entry,
        "stop": stop,
        "target": target,
        "cost": round(cost, 2),
        "risk_usd": round(risk_usd, 2),
        "reward_usd": round(reward_usd, 2),
        "reward_risk": round(reward_usd / risk_usd, 2) if risk_usd else 0.0,
        "bound_by": bound_by,
        "budget": round(budget, 2),
        "cash": round(float(cash), 2) if cash is not None else None,
        "limits": [{"name": name, "qty": _round_qty(q, entry),
                    "how": how} for name, q, how in limits],
    }

from __future__ import annotations

import calendar
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing

from ..store import list_signals
from . import paper
from .equities import equity_symbols
from .sizing import TradeError, size_signal
from .trading import live_price

SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT NOT NULL DEFAULT 'paper',
    armed_until INTEGER NOT NULL DEFAULT 0,
    armed_at TEXT,
    armed_by TEXT,
    day TEXT NOT NULL DEFAULT '',
    day_pnl REAL NOT NULL DEFAULT 0,
    day_trades INTEGER NOT NULL DEFAULT 0,
    consecutive_losses INTEGER NOT NULL DEFAULT 0,
    paused_until INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS auto_orders (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL UNIQUE,
    mode TEXT NOT NULL,
    symbol TEXT NOT NULL,
    qty REAL NOT NULL,
    entry REAL NOT NULL,
    sl REAL NOT NULL,
    tp REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    opened_at TEXT,
    closed_at TEXT,
    exit_price REAL,
    pnl REAL,
    fee REAL,
    note TEXT,
    sl_live REAL,
    partial INTEGER NOT NULL DEFAULT 0,
    pnl_part REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS auto_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    level TEXT NOT NULL DEFAULT 'info',
    stage TEXT NOT NULL,
    action TEXT NOT NULL,
    symbol TEXT,
    signal_id TEXT,
    reason TEXT,
    payload TEXT
);
"""

ARM_CONFIRM = {"paper": "ARM PAPER", "binance-testnet": "ARM TESTNET",
               "binance-live": "ARM LIVE"}
SUPPORTED_MODES = ("paper",)


def _cfg(cfg: dict) -> dict:
    return (cfg.get("trading") or {}).get("auto") or {}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _epoch(iso: str) -> int:
    try:
        return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return 0


def _db_path(cfg: dict) -> str:
    path = str(_cfg(cfg).get("db_path") or "data/auto.db")
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    return path


_READY = set()
_READY_LOCK = threading.Lock()
_WARNED = {}


def connect(cfg: dict) -> sqlite3.Connection:
    path = _db_path(cfg)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    with _READY_LOCK:
        fresh = path not in _READY
    if fresh:
        conn.executescript(SCHEMA)
        cols = {row[1] for row in conn.execute(
            "PRAGMA table_info(auto_orders)")}
        for name, ddl in (("sl_live", "REAL"),
                          ("partial", "INTEGER NOT NULL DEFAULT 0"),
                          ("pnl_part", "REAL NOT NULL DEFAULT 0"),
                          ("miss_count", "INTEGER NOT NULL DEFAULT 0")):
            if name not in cols:
                conn.execute("ALTER TABLE auto_orders ADD COLUMN %s %s"
                             % (name, ddl))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.commit()
        with _READY_LOCK:
            _READY.add(path)
    return conn


def init(cfg: dict) -> None:
    with closing(connect(cfg)) as conn, conn:
        conn.execute(
            "INSERT OR IGNORE INTO auto_state (id, mode, day) VALUES (1, ?, ?)",
            (str(_cfg(cfg).get("mode") or "paper"), _today()))
        conn.commit()


def log(cfg: dict, stage: str, action: str, reason: str = "",
        symbol: str = None, signal_id: str = None, level: str = "info",
        payload: str = None) -> None:
    with closing(connect(cfg)) as conn, conn:
        conn.execute(
            """INSERT INTO auto_events
               (ts, level, stage, action, symbol, signal_id, reason, payload)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (_now(), level, stage, action, symbol, signal_id, reason, payload))
        conn.commit()


def _log_skip_once(cfg: dict, signal_id: str, reason: str,
                   symbol: str = None) -> None:
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                           time.gmtime(time.time() - 1800))
    with closing(connect(cfg)) as conn:
        hit = conn.execute(
            """SELECT 1 FROM auto_events
               WHERE signal_id = ? AND action = 'SKIP' AND reason = ?
                 AND ts >= ? LIMIT 1""",
            (signal_id, reason, cutoff)).fetchone()
    if not hit:
        log(cfg, "filter", "SKIP", reason, symbol=symbol, signal_id=signal_id)


def _get_state(cfg: dict) -> dict:
    init(cfg)
    with closing(connect(cfg)) as conn:
        row = conn.execute("SELECT * FROM auto_state WHERE id = 1").fetchone()
    return dict(row)


def _set_state(cfg: dict, **fields) -> None:
    if not fields:
        return
    init(cfg)
    allowed = {"mode", "armed_until", "armed_at", "armed_by", "day", "day_pnl",
               "day_trades", "consecutive_losses", "paused_until"}
    fields = {key: value for key, value in fields.items() if key in allowed}
    columns = ", ".join("%s = ?" % key for key in fields)
    values = list(fields.values()) + [_now()]
    with closing(connect(cfg)) as conn, conn:
        conn.execute("UPDATE auto_state SET %s, updated_at = ? WHERE id = 1"
                     % columns, values)
        conn.commit()


def _open_orders(cfg: dict) -> list:
    with closing(connect(cfg)) as conn:
        rows = conn.execute(
            "SELECT * FROM auto_orders WHERE status = 'open' "
            "ORDER BY opened_at").fetchall()
    return [dict(row) for row in rows]


def _drop_stale_pending(cfg: dict) -> None:
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                           time.gmtime(time.time() - 300))
    with closing(connect(cfg)) as conn, conn:
        rows = conn.execute(
            "SELECT * FROM auto_orders WHERE status = 'pending' "
            "AND opened_at < ?", (cutoff,)).fetchall()
        if not rows:
            return
        held = {item["symbol"]: item for item in
                paper.state(cfg)["positions"]}
        for row in rows:
            position = held.get(row["symbol"])
            qty = float(position.get("qty") or 0) if position else 0.0
            if qty > 1e-9:
                # The process died between the paper fill and the ledger
                # update; the position is real, so keep managing it.
                conn.execute(
                    "UPDATE auto_orders SET status = 'open', qty = ?, "
                    "entry = ?, miss_count = 0 WHERE id = ?",
                    (min(float(row["qty"] or 0), qty) or qty,
                     float(position.get("avg_price") or row["entry"]), row["id"]))
                conn.commit()
                log(cfg, "entry", "RESUME",
                    "restart ke baad adhoori entry resume hui",
                    symbol=row["symbol"], signal_id=row["signal_id"])
                continue
            conn.execute(
                "UPDATE auto_orders SET status = 'error', note = ? WHERE id = ?",
                ("entry complete nahi hui", row["id"]))
            conn.commit()
            log(cfg, "entry", "RECONCILE",
                "pending order stale tha — error mark kiya",
                symbol=row["symbol"], signal_id=row["signal_id"],
                level="warn")


def _has_order(cfg: dict, signal_id: str) -> bool:
    with closing(connect(cfg)) as conn:
        return conn.execute(
            "SELECT 1 FROM auto_orders WHERE signal_id = ?",
            (signal_id,)).fetchone() is not None


def _events(cfg: dict, limit: int = 50) -> list:
    with closing(connect(cfg)) as conn:
        rows = conn.execute(
            "SELECT * FROM auto_events ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),)).fetchall()
    return [dict(row) for row in rows]


def events(cfg: dict, limit: int = 50) -> dict:
    return {"events": _events(cfg, limit)}


def status(cfg: dict) -> dict:
    auto = _cfg(cfg)
    state = _get_state(cfg)
    now = time.time()
    opens = _open_orders(cfg)
    armed_until = int(state.get("armed_until") or 0)
    return {
        "enabled": bool(auto.get("enabled")),
        "mode": state.get("mode") or auto.get("mode") or "paper",
        "armed": armed_until > now,
        "armed_until": armed_until,
        "seconds_left": max(0, int(armed_until - now)),
        "paused_until": int(state.get("paused_until") or 0),
        "day": state.get("day") or _today(),
        "day_pnl": round(float(state.get("day_pnl") or 0), 2),
        "day_trades": int(state.get("day_trades") or 0),
        "consecutive_losses": int(state.get("consecutive_losses") or 0),
        "open": [{"symbol": row["symbol"], "qty": row["qty"],
                  "entry": row["entry"], "sl": row["sl"], "tp": row["tp"],
                  "opened_at": row["opened_at"]} for row in opens],
        "limits": {
            "risk_per_trade_usd": float(auto.get("risk_per_trade_usd") or 0),
            "max_order_usd": float(auto.get("max_order_usd") or 0),
            "max_open_positions": int(auto.get("max_open_positions") or 0),
            "max_trades_per_day": int(auto.get("max_trades_per_day") or 0),
            "daily_loss_limit_usd": float(
                auto.get("daily_loss_limit_usd") or 0),
            "max_consecutive_losses": int(
                auto.get("max_consecutive_losses") or 0),
            "cooldown_minutes": int(auto.get("cooldown_minutes") or 0),
            "min_confidence": float(auto.get("min_confidence") or 0),
            "max_signal_age_minutes": int(
                auto.get("max_signal_age_minutes") or 0),
            "fee_bps": float(auto.get("fee_bps") or 0),
            "slippage_bps": float(auto.get("slippage_bps") or 0),
            "markets": list(auto.get("markets") or []),
            "strategies": list(auto.get("strategies") or []),
            "timeframes": list(auto.get("timeframes") or []),
            "symbols": list(auto.get("symbols") or []),
            "exclude_symbols": list(auto.get("exclude_symbols") or []),
            "max_hold_hours": float(auto.get("max_hold_hours") or 0),
            "skip_equity_tokens": bool(auto.get("skip_equity_tokens")),
        },
        "events": _events(cfg, 20),
    }


def arm(cfg: dict, minutes: int = None, confirm: str = "",
        mode: str = "paper", actor: str = "api") -> dict:
    auto = _cfg(cfg)
    if not auto.get("enabled"):
        raise TradeError("auto demo config mein band hai (trading.auto.enabled)")
    mode = str(mode or auto.get("mode") or "paper").strip().lower()
    if mode not in SUPPORTED_MODES:
        raise TradeError(
            "abhi sirf paper auto demo available hai; testnet/live phase baad "
            "mein aayega")
    expected = ARM_CONFIRM[mode]
    if str(confirm or "").strip().upper() != expected:
        raise TradeError("arm karne ke liye confirm: %s likhein" % expected)
    minutes = int(minutes if minutes is not None
                  else auto.get("arm_minutes") or 480)
    ceiling = int(auto.get("max_arm_minutes") or 1440)
    minutes = max(5, min(minutes, ceiling))
    until = int(time.time()) + minutes * 60
    _set_state(cfg, mode=mode, armed_until=until, armed_at=_now(),
               armed_by=actor, paused_until=0)
    log(cfg, "arm", "ARM", "%d minute ke liye paper auto demo arm hua" % minutes)
    return status(cfg)


def disarm(cfg: dict, reason: str = "manual") -> dict:
    _set_state(cfg, armed_until=0)
    log(cfg, "arm", "DISARM", reason, level="warn")
    return status(cfg)


def _close(cfg: dict, row: dict, fill: float, reason: str) -> dict:
    auto = _cfg(cfg)
    fee_bps = float(auto.get("fee_bps") or 0)
    available = next((float(item.get("qty") or 0) for item in
                      paper.state(cfg)["positions"]
                      if item.get("symbol") == row["symbol"]), 0.0)
    qty = min(float(row["qty"]), available)
    if qty <= 1e-9:
        misses = int(row.get("miss_count") or 0) + 1
        if misses < 3:
            with closing(connect(cfg)) as conn, conn:
                conn.execute(
                    "UPDATE auto_orders SET miss_count = ? WHERE id = ?",
                    (misses, row["id"]))
                conn.commit()
            # A transient miss (busy/locked paper DB during a restart) must not
            # wipe a live position, so only the third check in a row closes.
            log(cfg, "exit", "RECONCILE",
                "paper position abhi nahi mila (check %d/3) — order open rakha"
                % misses, symbol=row["symbol"], signal_id=row["signal_id"],
                level="warn")
            return {}
        with closing(connect(cfg)) as conn, conn:
            conn.execute(
                "UPDATE auto_orders SET status = 'closed', closed_at = ?, "
                "note = ? WHERE id = ?",
                (_now(), "position missing", row["id"]))
            conn.commit()
        log(cfg, "exit", "RECONCILE", "paper position nahi mila",
            symbol=row["symbol"], signal_id=row["signal_id"], level="warn")
        return {}
    sig = {"id": row["signal_id"], "symbol": row["symbol"], "market": "crypto"}
    try:
        result = paper.place(cfg, sig, qty, price=fill,
                             side="sell", mode="auto", note=reason,
                             fee_bps=fee_bps)
    except TradeError as exc:
        log(cfg, "exit", "ERROR", str(exc), symbol=row["symbol"],
            signal_id=row["signal_id"], level="error")
        return {}
    pnl = float(result.get("pnl") or 0)
    if "pnl_part" in row.keys():
        pnl += float(row["pnl_part"] or 0)
    with closing(connect(cfg)) as conn, conn:
        conn.execute(
            """UPDATE auto_orders SET status = 'closed', closed_at = ?,
               exit_price = ?, pnl = ?, fee = ?, note = ? WHERE id = ?""",
            (_now(), fill, pnl, result.get("fee"), reason, row["id"]))
        conn.commit()
    state = _get_state(cfg)
    losses = int(state.get("consecutive_losses") or 0)
    losses = losses + 1 if pnl < 0 else 0
    updates = {
        "day_pnl": float(state.get("day_pnl") or 0) + pnl,
        "day_trades": int(state.get("day_trades") or 0),
        "consecutive_losses": losses,
    }
    was_paused = int(state.get("paused_until") or 0) > time.time()
    if pnl >= 0:
        # A win resets the streak, so an active loss cooldown must end too.
        updates["paused_until"] = 0
    limit = int(auto.get("max_consecutive_losses") or 0)
    if limit and losses >= limit:
        updates["paused_until"] = int(time.time()) + int(
            auto.get("cooldown_minutes") or 0) * 60
        log(cfg, "risk", "PAUSE",
            "%d lagatar loss — cooldown %d minute"
            % (losses, int(auto.get("cooldown_minutes") or 0)),
            symbol=row["symbol"], signal_id=row["signal_id"], level="warn")
    _set_state(cfg, **updates)
    if was_paused and pnl >= 0:
        log(cfg, "risk", "RESUME", "win ke baad cooldown clear",
            symbol=row["symbol"], signal_id=row["signal_id"], level="info")
    log(cfg, "exit", "EXIT",
        "%s · $%+.2f (fill %s)" % (reason, pnl, fill),
        symbol=row["symbol"], signal_id=row["signal_id"],
        level="info" if pnl >= 0 else "warn")
    return {"pnl": pnl, "price": fill}


def _enter(cfg: dict, signal: dict, price: float) -> dict:
    auto = _cfg(cfg)
    slip = float(auto.get("slippage_bps") or 0)
    fee_bps = float(auto.get("fee_bps") or 0)
    budget = float((cfg.get("trading") or {}).get("budget") or 0)
    rules = dict(cfg.get("trading") or {})
    risk = float(auto.get("risk_per_trade_usd") or 0)
    if risk > 0:
        rules["max_loss_per_trade_usd"] = risk
    cap = float(auto.get("max_order_usd") or 0)
    if cap > 0:
        rules["max_order_usd"] = cap
    sizing_cfg = dict(cfg)
    sizing_cfg["trading"] = rules
    fill = price * (1.0 + slip / 10_000.0)
    sl = float(signal.get("sl") or 0)
    take = float(signal.get("tp1") or 0)
    risk_per_unit = fill - sl
    reward_per_unit = take - fill
    min_rr = float(auto.get("min_entry_rr") or 0)
    min_target = float(auto.get("min_target_pct") or 0)
    if risk_per_unit <= 0 or reward_per_unit <= 0:
        _log_skip_once(cfg, signal["id"],
                       "late entry — price SL/TP cross kar chuka",
                       signal.get("symbol"))
        return {}
    if min_rr and reward_per_unit / risk_per_unit < min_rr:
        _log_skip_once(cfg, signal["id"],
                       "late entry — remaining RR kam", signal.get("symbol"))
        return {}
    if min_target and reward_per_unit / fill < min_target:
        _log_skip_once(cfg, signal["id"],
                       "target bahut qareeb — costs cover nahi",
                       signal.get("symbol"))
        return {}
    max_drift = float(auto.get("max_entry_drift_pct") or 0)
    signal_entry = float(signal.get("entry") or 0)
    if max_drift and signal_entry > 0:
        drift = (fill - signal_entry) / signal_entry
        if drift < -max_drift:
            # Price already gave back the breakout level, so the setup failed;
            # a far-away target is not worth a falling knife.
            _log_skip_once(cfg, signal["id"],
                           "late entry — price signal se %.2f%% neeche"
                           % (drift * 100), signal.get("symbol"))
            return {}
    try:
        cash = paper.cash(cfg)
        # Size at the real fill (entry + slippage), not the signal entry, so
        # the cash limit cannot be blown by the slippage markup.
        sig_for_size = dict(signal)
        sig_for_size["entry"] = fill
        sizing = size_signal(sig_for_size, sizing_cfg, cash=cash,
                             budget=budget)
    except TradeError as exc:
        _log_skip_once(cfg, signal.get("id"), str(exc),
                       signal.get("symbol"))
        return {}
    qty = float(sizing["qty"])
    min_notional = float(auto.get("min_order_usd") or 0)
    if min_notional and qty * fill < min_notional:
        _log_skip_once(cfg, signal["id"],
                       "notional bahut chhota ($%.2f) — cash kam hai"
                       % (qty * fill), signal.get("symbol"))
        return {}
    if qty <= 0:
        _log_skip_once(cfg, signal["id"], "qty zero", signal.get("symbol"))
        return {}
    if qty * fill > cash + 1e-9:
        _log_skip_once(cfg, signal["id"], "paper cash kam hai",
                       signal.get("symbol"))
        return {}
    order_id = uuid.uuid4().hex[:12]
    try:
        with closing(connect(cfg)) as conn, conn:
            conn.execute(
                """INSERT INTO auto_orders
                   (id, signal_id, mode, symbol, qty, entry, sl, tp, status,
                    opened_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                (order_id, signal.get("id"), "paper", signal.get("symbol"),
                 qty, fill, signal.get("sl"), signal.get("tp1"), _now()))
            conn.commit()
    except sqlite3.IntegrityError:
        return {}
    try:
        result = paper.place(cfg, signal, qty, price=fill, side="buy",
                             mode="auto", note="auto demo", fee_bps=fee_bps)
    except TradeError as exc:
        with closing(connect(cfg)) as conn, conn:
            conn.execute("DELETE FROM auto_orders WHERE id = ?", (order_id,))
            conn.commit()
        log(cfg, "entry", "ERROR", str(exc), symbol=signal.get("symbol"),
            signal_id=signal.get("id"), level="error")
        return {}
    with closing(connect(cfg)) as conn, conn:
        conn.execute(
            "UPDATE auto_orders SET status = 'open', entry = ?, fee = ? "
            "WHERE id = ?", (fill, result.get("fee"), order_id))
        conn.commit()
    state = _get_state(cfg)
    _set_state(cfg, day_trades=int(state.get("day_trades") or 0) + 1)
    log(cfg, "entry", "ENTER",
        "conf %.1f · $%.0f notional · fill %s · risk $%.2f"
        % (float(signal.get("confidence") or 0), qty * fill, fill,
           float(sizing.get("risk_usd") or 0)),
        symbol=signal.get("symbol"), signal_id=signal.get("id"))
    return {"order_id": order_id, "qty": qty, "price": fill}


def abandon(cfg: dict, reason: str = "paper account reset") -> int:
    """Close auto bookkeeping without selling (paper ledger is being wiped)."""
    with closing(connect(cfg)) as conn, conn:
        rows = conn.execute(
            "SELECT id FROM auto_orders WHERE status IN ('open', 'pending')"
        ).fetchall()
        conn.execute(
            """UPDATE auto_orders SET status = 'closed', closed_at = ?, note = ?
               WHERE status IN ('open', 'pending')""", (_now(), reason))
        conn.commit()
    if rows:
        log(cfg, "exit", "RESET", "%d auto order(s) band — %s" % (len(rows), reason),
            level="warn")
    return len(rows)


def flatten(cfg: dict, reason: str = "flatten") -> dict:
    auto = _cfg(cfg)
    slip = float(auto.get("slippage_bps") or 0)
    closed = []
    for row in _open_orders(cfg):
        price = live_price(row["symbol"], "crypto")
        if price <= 0:
            log(cfg, "exit", "ERROR", "price nahi mila",
                symbol=row["symbol"], signal_id=row["signal_id"],
                level="error")
            continue
        fill = price * (1.0 - slip / 10_000.0)
        done = _close(cfg, row, fill, reason)
        if done:
            closed.append({"symbol": row["symbol"], **done})
    if closed:
        log(cfg, "exit", "FLATTEN", "%d position(s) band" % len(closed),
            level="warn")
    return {"closed": closed, "count": len(closed)}


def _roll_day(cfg: dict) -> None:
    state = _get_state(cfg)
    today = _today()
    if state.get("day") != today:
        _set_state(cfg, day=today, day_pnl=0.0, day_trades=0)


def _expire_arm(cfg: dict) -> None:
    state = _get_state(cfg)
    until = int(state.get("armed_until") or 0)
    if until and until <= time.time():
        _set_state(cfg, armed_until=0)
        log(cfg, "arm", "DISARM", "arming ka waqt khatam", level="warn")


def _monitor(cfg: dict) -> list:
    auto = _cfg(cfg)
    slip = float(auto.get("slippage_bps") or 0)
    fee_bps = float(auto.get("fee_bps") or 0)
    part_r = float(auto.get("partial_r") or 0)
    part_frac = float(auto.get("partial_frac") or 0)
    trail_r = float(auto.get("trail_r") or 0)
    max_hold = float(auto.get("max_hold_hours") or 0) * 3600.0
    exits = []
    for row in _open_orders(cfg):
        price = live_price(row["symbol"], "crypto")
        if price <= 0:
            continue
        entry = float(row["entry"])
        tp = float(row["tp"] or 0)
        risk = entry - float(row["sl"] or 0)
        sl_live = float(row["sl_live"] or 0) or float(row["sl"] or 0)
        partial = int(row["partial"] or 0)
        reason = fill = None
        if sl_live and price <= sl_live:
            if partial and sl_live >= entry - 1e-9:
                reason = "breakeven" if abs(sl_live - entry) <= 1e-9 \
                    else "trail stop"
            else:
                reason = "stop loss"
            fill = price * (1.0 - slip / 10_000.0)
        elif tp and price >= tp:
            # Book the target at the bid, not the last print: paper fills
            # should not pocket the spread that a real sell would pay.
            reason, fill = "target", tp * (1.0 - slip / 10_000.0)
        elif max_hold and _epoch(row["opened_at"]) \
                and time.time() - _epoch(row["opened_at"]) >= max_hold:
            reason = "time stop"
            fill = price * (1.0 - slip / 10_000.0)
        if reason:
            done = _close(cfg, row, fill, reason)
            if done:
                exits.append({"symbol": row["symbol"], **done})
            continue
        if risk <= 0:
            continue
        if (part_r and part_frac and not partial
                and price >= entry + part_r * risk):
            qty = float(row["qty"])
            sell = round(qty * part_frac, 8)
            if sell > 0 and qty - sell > 1e-9:
                sig = {"id": row["signal_id"], "symbol": row["symbol"],
                       "market": "crypto"}
                try:
                    result = paper.place(
                        cfg, sig, sell, price=price * (1.0 - slip / 10_000.0),
                        side="sell", mode="auto", note="partial",
                        fee_bps=fee_bps)
                except TradeError as exc:
                    log(cfg, "exit", "ERROR", str(exc), symbol=row["symbol"],
                        signal_id=row["signal_id"], level="error")
                    continue
                pnl = float(result.get("pnl") or 0)
                with closing(connect(cfg)) as conn, conn:
                    conn.execute(
                        "UPDATE auto_orders SET qty = ?, sl_live = ?, "
                        "partial = 1, pnl_part = ? WHERE id = ?",
                        (qty - sell, entry,
                         float(row["pnl_part"] or 0) + pnl, row["id"]))
                    conn.commit()
                log(cfg, "exit", "PARTIAL",
                    "%.0f%% %.1fR par book, stop breakeven"
                    % (part_frac * 100, part_r),
                    symbol=row["symbol"], signal_id=row["signal_id"])
                partial = 1
                sl_live = entry
        if trail_r and partial and risk:
            new_sl = max(entry, price - trail_r * risk)
            if new_sl > sl_live + 1e-12:
                with closing(connect(cfg)) as conn, conn:
                    conn.execute(
                        "UPDATE auto_orders SET sl_live = ? WHERE id = ?",
                        (new_sl, row["id"]))
                    conn.commit()
    return exits


def _risk_check(cfg: dict) -> bool:
    auto = _cfg(cfg)
    state = _get_state(cfg)
    limit = float(auto.get("daily_loss_limit_usd") or 0)
    pnl = float(state.get("day_pnl") or 0)
    if limit and pnl <= -limit and int(state.get("armed_until") or 0):
        log(cfg, "risk", "DISARM",
            "daily loss limit hit ($%.2f)" % pnl, level="error")
        _set_state(cfg, armed_until=0)
        if auto.get("flatten_on_daily_loss", True):
            flatten(cfg, reason="daily loss")
        return True
    return False


def _candidates(cfg: dict, now: float) -> list:
    auto = _cfg(cfg)
    signals = list_signals(cfg["db_path"], limit=100, status="active")
    markets = {str(item) for item in (auto.get("markets") or ["crypto"])}
    strategies = {str(item) for item in (auto.get("strategies") or [])}
    timeframes = {str(item) for item in (auto.get("timeframes") or [])}
    symbols = {str(item).upper() for item in (auto.get("symbols") or [])}
    excluded = {str(item).upper()
                for item in (auto.get("exclude_symbols") or [])}
    equities = set()
    if auto.get("skip_equity_tokens"):
        equities, source = equity_symbols(cfg)
        if source == "none":
            key = _db_path(cfg)
            if time.time() - _WARNED.get(key, 0) > 3600:
                _WARNED[key] = time.time()
                log(cfg, "filter", "WARN",
                    "bStocks list nahi mili — equity filter is waqt off hai",
                    level="warn")
    min_conf = float(auto.get("min_confidence") or 0)
    max_age = int(auto.get("max_signal_age_minutes") or 0) * 60
    open_symbols = {str(row["symbol"]).upper() for row in _open_orders(cfg)}
    out = []
    for row in signals:
        symbol = str(row.get("symbol", "")).upper()
        if row.get("market") not in markets:
            continue
        if strategies and row.get("strategy") not in strategies:
            continue
        if timeframes and str(row.get("timeframe") or "") not in timeframes:
            continue
        if symbols and symbol not in symbols:
            continue
        if symbol in excluded:
            _log_skip_once(cfg, row["id"], "symbol auto list se excluded hai",
                           symbol)
            continue
        if symbol in equities:
            _log_skip_once(cfg, row["id"],
                           "tokenized stock (bStocks) — auto skip", symbol)
            continue
        if float(row.get("confidence") or 0) < min_conf:
            continue
        if symbol in open_symbols:
            continue
        created = _epoch(row.get("created_at"))
        if max_age and (not created or now - created > max_age):
            continue
        if _has_order(cfg, row["id"]):
            continue
        out.append(row)
    return out


def poll_once(cfg: dict) -> dict:
    auto = _cfg(cfg)
    init(cfg)
    _roll_day(cfg)
    _expire_arm(cfg)
    _drop_stale_pending(cfg)
    summary = {"entered": [], "exited": [], "skipped": 0, "disarmed": False}
    summary["exited"] = _monitor(cfg)
    if _risk_check(cfg):
        summary["disarmed"] = True
    state = _get_state(cfg)
    armed = int(state.get("armed_until") or 0) > time.time()
    if not (auto.get("enabled") and armed):
        return summary
    if int(state.get("paused_until") or 0) > time.time():
        return summary
    opens = len(_open_orders(cfg))
    max_open = int(auto.get("max_open_positions") or 0)
    max_day = int(auto.get("max_trades_per_day") or 0)
    now = time.time()
    for signal in _candidates(cfg, now):
        if max_open and opens >= max_open:
            _log_skip_once(cfg, signal["id"], "max open positions reached",
                           signal.get("symbol"))
            summary["skipped"] += 1
            continue
        if max_day and int(state.get("day_trades") or 0) >= max_day:
            _log_skip_once(cfg, signal["id"], "max trades per day reached",
                           signal.get("symbol"))
            summary["skipped"] += 1
            continue
        price = live_price(signal.get("symbol"), signal.get("market"))
        if price <= 0:
            _log_skip_once(cfg, signal["id"], "live price nahi mila",
                           signal.get("symbol"))
            summary["skipped"] += 1
            continue
        entered = _enter(cfg, signal, price)
        if entered:
            opens += 1
            state = _get_state(cfg)
            summary["entered"].append({"symbol": signal.get("symbol"), **entered})
    return summary


_thread = None
_thread_lock = threading.Lock()
_stop_event = threading.Event()


def _loop(cfg: dict) -> None:
    auto = _cfg(cfg)
    interval = max(5, int(auto.get("poll_seconds") or 15))
    try:
        init(cfg)
        resumed = _open_orders(cfg)
        if resumed:
            log(cfg, "loop", "RESUME",
                "%d open position(s) restart ke baad resume" % len(resumed))
    except Exception:
        pass
    while not _stop_event.is_set():
        try:
            result = poll_once(cfg)
            for item in result["entered"]:
                print("auto ENTER %s %.6f @ %.6f"
                      % (item["symbol"], item["qty"], item["price"]), flush=True)
            for item in result["exited"]:
                print("auto EXIT %s @ %.6f $%+.2f"
                      % (item["symbol"], item["price"], item["pnl"]),
                      flush=True)
        except Exception as exc:  # keep the executor alive
            try:
                log(cfg, "loop", "ERROR", str(exc), level="error")
            except Exception:
                pass
            print("auto error: %s" % exc, flush=True)
        _stop_event.wait(interval)


def start(cfg: dict) -> bool:
    global _thread
    with _thread_lock:
        if _thread and _thread.is_alive():
            return False
        _stop_event.clear()
        _thread = threading.Thread(target=_loop, args=(cfg,), daemon=True,
                                   name="auto-trader")
        _thread.start()
    return True


def stop(timeout: float = 5.0) -> bool:
    """Request a clean executor shutdown; safe to call more than once."""
    global _thread
    _stop_event.set()
    thread = _thread
    if thread and thread.is_alive() and thread is not threading.current_thread():
        thread.join(max(0.1, float(timeout)))
    stopped = not (thread and thread.is_alive())
    if stopped:
        with _thread_lock:
            if _thread is thread:
                _thread = None
    return stopped

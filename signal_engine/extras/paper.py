from __future__ import annotations

import datetime as dt
import glob
import os
import re
import shutil
import sqlite3
import time
import uuid

from .sizing import TradeError

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    cash REAL NOT NULL,
    start_cash REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_orders (
    id TEXT PRIMARY KEY,
    signal_id TEXT,
    symbol TEXT NOT NULL,
    market TEXT,
    side TEXT NOT NULL,
    qty REAL NOT NULL,
    price REAL NOT NULL,
    sl REAL,
    tp1 REAL,
    tp2 REAL,
    fee REAL NOT NULL DEFAULT 0,
    pnl REAL,
    status TEXT NOT NULL,
    mode TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_positions (
    symbol TEXT PRIMARY KEY,
    market TEXT,
    qty REAL NOT NULL,
    avg_price REAL NOT NULL,
    sl REAL,
    tp1 REAL,
    tp2 REAL,
    signal_id TEXT,
    opened_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_paper_orders_at ON paper_orders (created_at);
"""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _db_path(cfg: dict) -> str:
    path = (cfg.get("trading") or {}).get("db_path") or "data/paper.db"
    return path


def connect(cfg: dict) -> sqlite3.Connection:
    path = _db_path(cfg)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    budget = float((cfg.get("trading") or {}).get("budget") or 1000.0)
    conn.execute(
        "INSERT OR IGNORE INTO paper_account (id, cash, start_cash) VALUES (1, ?, ?)",
        (budget, budget))
    conn.commit()
    return conn


def _account(conn) -> dict:
    row = conn.execute("SELECT cash, start_cash FROM paper_account WHERE id = 1").fetchone()
    return {"cash": float(row["cash"]), "start_cash": float(row["start_cash"])}


def state(cfg: dict, prices: dict = None) -> dict:
    with connect(cfg) as conn:
        account = _account(conn)
        positions = [dict(row) for row in conn.execute(
            "SELECT * FROM paper_positions ORDER BY opened_at DESC")]
        orders = [dict(row) for row in conn.execute(
            "SELECT * FROM paper_orders ORDER BY created_at DESC LIMIT 60")]
    prices = prices or {}
    value = 0.0
    for position in positions:
        last = float(prices.get(position["symbol"]) or position["avg_price"])
        position["last"] = last
        position["value"] = round(position["qty"] * last, 2)
        position["unrealized"] = round(
            (last - position["avg_price"]) * position["qty"], 2)
        value += position["value"]
    account["positions"] = positions
    account["orders"] = orders
    account["equity"] = round(account["cash"] + value, 2)
    account["position_value"] = round(value, 2)
    account["pnl"] = round(account["equity"] - account["start_cash"], 2)
    return account


def place(cfg: dict, signal: dict, qty: float, price: float = None,
          side: str = "buy", mode: str = "paper", note: str = "",
          fee_bps: float = None) -> dict:
    side = (side or "buy").lower()
    if side not in ("buy", "sell"):
        raise TradeError("side buy ya sell honi chahiye")
    qty = float(qty or 0)
    if qty <= 0:
        raise TradeError("qty zero hai")
    price = float(price if price is not None else signal.get("entry") or 0)
    if price <= 0:
        raise TradeError("price zero hai")
    symbol = str(signal.get("symbol") or "").upper()
    if not symbol:
        raise TradeError("signal mein symbol nahi hai")
    fee_bps = float(fee_bps if fee_bps is not None
                    else (cfg.get("fee_bps") or 0))
    fee = round(qty * price * fee_bps / 10_000.0, 6)

    with connect(cfg) as conn:
        account = _account(conn)
        position = conn.execute(
            "SELECT * FROM paper_positions WHERE symbol = ?", (symbol,)).fetchone()
        pnl = None
        if side == "buy":
            total = qty * price + fee
            if total > account["cash"] + 1e-9:
                raise TradeError(
                    "paper cash kam hai: $%.2f chahiye, $%.2f mojood"
                    % (total, account["cash"]))
            conn.execute("UPDATE paper_account SET cash = cash - ? WHERE id = 1",
                         (total,))
            if position:
                new_qty = position["qty"] + qty
                new_avg = (position["qty"] * position["avg_price"] + qty * price) / new_qty
                conn.execute(
                    """UPDATE paper_positions SET qty = ?, avg_price = ?, sl = ?,
                       tp1 = ?, tp2 = ?, signal_id = ? WHERE symbol = ?""",
                    (new_qty, new_avg, signal.get("sl"), signal.get("tp1"),
                     signal.get("tp2"), signal.get("id"), symbol))
            else:
                conn.execute(
                    """INSERT INTO paper_positions
                       (symbol, market, qty, avg_price, sl, tp1, tp2, signal_id, opened_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (symbol, signal.get("market"), qty, price, signal.get("sl"),
                     signal.get("tp1"), signal.get("tp2"), signal.get("id"), _now()))
        else:
            if not position:
                raise TradeError("%s ka koi paper position nahi" % symbol)
            if qty > position["qty"] + 1e-9:
                raise TradeError("sirf %.8f %s mojood hai" % (position["qty"], symbol))
            pnl = round((price - position["avg_price"]) * qty - fee, 6)
            conn.execute("UPDATE paper_account SET cash = cash + ? WHERE id = 1",
                         (qty * price - fee,))
            left = position["qty"] - qty
            if left <= 1e-9:
                conn.execute("DELETE FROM paper_positions WHERE symbol = ?", (symbol,))
            else:
                conn.execute("UPDATE paper_positions SET qty = ? WHERE symbol = ?",
                             (left, symbol))

        order_id = uuid.uuid4().hex[:12]
        conn.execute(
            """INSERT INTO paper_orders
               (id, signal_id, symbol, market, side, qty, price, sl, tp1, tp2,
                fee, pnl, status, mode, note, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (order_id, signal.get("id"), symbol, signal.get("market"), side,
             qty, price, signal.get("sl"), signal.get("tp1"), signal.get("tp2"),
             fee, pnl, "filled", mode, note, _now()))
        conn.commit()
    return {
        "id": order_id, "symbol": symbol, "side": side, "qty": qty,
        "price": price, "fee": fee, "pnl": pnl, "status": "filled",
        "mode": mode, "note": note, "created_at": _now(),
    }


def reset(cfg: dict) -> dict:
    path = _db_path(cfg)
    backup = None
    if os.path.exists(path):
        stamp = _stamp()
        backup = "%s.bak-%s" % (path, stamp)
        try:
            shutil.copy(path, backup)
        except OSError:
            backup = None
    with connect(cfg) as conn:
        account = _account(conn)
        conn.execute("UPDATE paper_account SET cash = start_cash WHERE id = 1")
        conn.execute("DELETE FROM paper_positions")
        conn.execute("DELETE FROM paper_orders")
        conn.commit()
    return {"reset": True, "cash": account["start_cash"], "backup": backup}


def cash(cfg: dict) -> float:
    with connect(cfg) as conn:
        return _account(conn)["cash"]


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S", time.gmtime())


def backups(cfg: dict) -> list:
    path = os.path.abspath(_db_path(cfg))
    folder, name = os.path.dirname(path), os.path.basename(path)
    items = []
    for entry in glob.glob(os.path.join(folder, name + ".bak-*")):
        try:
            stat = os.stat(entry)
        except OSError:
            continue
        label = os.path.basename(entry)
        parsed = re.search(r"bak-(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})$", label)
        created = ("%s-%s-%sT%s:%s:%sZ" % parsed.groups()) if parsed else \
            time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stat.st_mtime))
        items.append({
            "name": label,
            "size": stat.st_size,
            "modified": created,
        })
    items.sort(key=lambda item: item["name"], reverse=True)
    return items


def restore(cfg: dict, name: str = "") -> dict:
    path = _db_path(cfg)
    items = backups(cfg)
    if not items:
        raise TradeError("koi paper backup nahi mila")
    chosen = next((item for item in items if item["name"] == name), items[0])
    source = os.path.join(os.path.dirname(os.path.abspath(path)), chosen["name"])
    try:
        with sqlite3.connect(source) as check:
            tables = {row[0] for row in check.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error as exc:
        raise TradeError("backup padha nahi ja saka: %s" % exc)
    if not {"paper_account", "paper_orders", "paper_positions"} <= tables:
        raise TradeError("backup valid paper database nahi hai")
    if os.path.exists(path):
        try:
            shutil.copy(path, "%s.pre-restore-%s" % (path, _stamp()))
        except OSError:
            pass
    shutil.copy(source, path)
    return {"restored": chosen["name"], "modified": chosen["modified"]}

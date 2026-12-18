from __future__ import annotations

import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    market TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    strategy TEXT NOT NULL,
    side TEXT NOT NULL,
    entry REAL NOT NULL,
    sl REAL NOT NULL,
    tp1 REAL NOT NULL,
    tp2 REAL NOT NULL,
    rr REAL NOT NULL,
    confidence REAL NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    note TEXT,
    delivered_at TEXT,
    tags TEXT,
    UNIQUE (market, symbol, timeframe, strategy, created_at)
);
CREATE INDEX IF NOT EXISTS idx_signals_status ON signals (status, created_at);
"""


def connect(db_path: str) -> sqlite3.Connection:
    parent = os.path.dirname(os.path.abspath(db_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(signals)")}
    if "delivered_at" not in columns:
        conn.execute("ALTER TABLE signals ADD COLUMN delivered_at TEXT")
    if "tags" not in columns:
        conn.execute("ALTER TABLE signals ADD COLUMN tags TEXT")
    conn.commit()
    return conn


def _row(row) -> dict:
    data = dict(row)
    raw = data.get("tags")
    try:
        tags = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        tags = []
    data["tags"] = tags if isinstance(tags, list) else []
    return data


def save_signal(db_path: str, signal: dict) -> bool:
    """Insert a signal. Returns False when an identical one already exists."""
    with connect(db_path) as conn:
        try:
            conn.execute(
                """INSERT INTO signals
                   (id, symbol, market, timeframe, strategy, side, entry, sl,
                    tp1, tp2, rr, confidence, status, created_at, note, tags)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    signal["id"], signal["symbol"], signal["market"],
                    signal["timeframe"], signal["strategy"], signal["side"],
                    signal["entry"], signal["sl"], signal["tp1"],
                    signal["tp2"], signal["rr"], signal["confidence"],
                    signal.get("status", "active"), signal["created_at"],
                    signal.get("note", ""),
                    json.dumps(signal.get("tags") or []),
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False


def list_signals(db_path: str, limit: int = 50, status: str = None,
                 market: str = None, undelivered: bool = False) -> list:
    clauses = []
    values = []
    if status:
        clauses.append("status = ?")
        values.append(status)
    if market:
        clauses.append("market = ?")
        values.append(market)
    if undelivered:
        clauses.append("delivered_at IS NULL")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    values.append(limit)
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM signals%s ORDER BY created_at DESC LIMIT ?" % where,
            values,
        ).fetchall()
        return [_row(row) for row in rows]


def expire_stale(db_path: str, max_age_minutes: int) -> int:
    """Mark active signals older than the entry window as expired."""
    try:
        minutes = int(max_age_minutes)
    except (TypeError, ValueError):
        return 0
    if minutes <= 0:
        return 0
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                           time.gmtime(time.time() - minutes * 60))
    with connect(db_path) as conn:
        cur = conn.execute(
            "UPDATE signals SET status = 'expired' "
            "WHERE status = 'active' AND created_at < ?", (cutoff,))
        conn.commit()
        return cur.rowcount


def get_signal(db_path: str, signal_id: str) -> dict:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM signals WHERE id = ?",
                           (signal_id,)).fetchone()
        return _row(row) if row else None


def update_status(db_path: str, signal_id: str, status: str) -> bool:
    with connect(db_path) as conn:
        cursor = conn.execute("UPDATE signals SET status = ? WHERE id = ?",
                              (status, signal_id))
        return cursor.rowcount > 0


def has_session_signal(db_path: str, market: str, symbol: str, timeframe: str,
                       strategy: str, session_day: str) -> bool:
    with connect(db_path) as conn:
        row = conn.execute(
            """SELECT 1 FROM signals
               WHERE market = ? AND symbol = ? AND timeframe = ?
                 AND strategy = ? AND substr(created_at, 1, 10) = ?
               LIMIT 1""",
            (market, symbol, timeframe, strategy, session_day),
        ).fetchone()
        return row is not None


def mark_delivered(db_path: str, signal_ids, delivered_at: str) -> int:
    if not signal_ids:
        return 0
    placeholders = ",".join("?" for _ in signal_ids)
    with connect(db_path) as conn:
        cursor = conn.execute(
            "UPDATE signals SET delivered_at = ? WHERE id IN (%s)" % placeholders,
            [delivered_at] + list(signal_ids),
        )
        return cursor.rowcount


def export_json(db_path: str, limit: int = 50) -> str:
    return json.dumps(list_signals(db_path, limit=limit), indent=2)

"""Replay closed auto trades on 1m Binance candles and compare exit policies.

Run from the project root: python3 scripts/auto_exit_lab.py [symbols]
Entry fills, stops and targets come from data/auto.db; only the exit rule
changes, so differences are attributable to exit management.
"""
from __future__ import annotations

import calendar
import json
import os
import sqlite3
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DB = os.path.join(ROOT, "data", "auto.db")
BASE = "https://api.binance.com/api/v3/klines"
FEE_BPS = 10.0      # taker fee per side, matches trading.auto.fee_bps
SLIP_BPS = 8.0      # entry slip already baked into the stored fill


def klines(symbol, start_ms, end_ms):
    rows, cursor = [], start_ms
    while cursor < end_ms:
        params = {"symbol": symbol, "interval": "1m", "limit": 1000,
                  "startTime": cursor, "endTime": end_ms}
        url = BASE + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(url, timeout=20) as resp:
                batch = json.load(resp)
        except Exception as exc:
            print("  ! %s %s" % (symbol, exc))
            break
        if not isinstance(batch, list) or not batch:
            break
        rows.extend(batch)
        cursor = int(batch[-1][0]) + 60_000
        time.sleep(0.25)
    return [{"ts": int(r[0]), "open": float(r[1]), "high": float(r[2]),
             "low": float(r[3]), "close": float(r[4]), "vol": float(r[5])}
            for r in rows]


def fee_r(entry, risk, fraction=1.0):
    return (FEE_BPS / 10_000.0) * fraction * (entry / risk)


def simulate(candles, entry, sl, tp, policy):
    risk = entry - sl
    if risk <= 0 or tp <= entry:
        return None
    if policy == "current":
        part_r, part_frac, trail_r, trail_gap = 0.5, 0.7, 1.5, 1.5
    elif policy == "p05_50_t1":
        part_r, part_frac, trail_r, trail_gap = 0.5, 0.5, 1.0, 1.0
    elif policy == "p075_50_t15":
        part_r, part_frac, trail_r, trail_gap = 0.75, 0.5, 1.5, 1.5
    elif policy == "p1_50_t15":
        part_r, part_frac, trail_r, trail_gap = 1.0, 0.5, 1.5, 1.5
    elif policy == "p1_50_t1":
        part_r, part_frac, trail_r, trail_gap = 1.0, 0.5, 1.0, 1.0
    elif policy == "no_partial":
        part_r, part_frac, trail_r, trail_gap = None, 0.0, None, 1.5
    elif policy == "be_1r":
        part_r, part_frac, trail_r, trail_gap = None, 0.0, 1.0, 1.5
    elif policy.startswith("time_"):
        part_r, part_frac, trail_r, trail_gap = None, 0.0, None, 1.5
        limit = int(policy.split("_")[1])
        if len(candles) > limit * 60:
            candles = candles[:limit * 60]
    elif policy == "new":
        part_r, part_frac, trail_r, trail_gap = 0.75, 0.5, 1.5, 1.5
        if len(candles) > 12 * 60:
            candles = candles[:12 * 60]
    elif policy == "p1_50_keep":
        part_r, part_frac, trail_r, trail_gap = 1.0, 0.5, None, 1.5
    else:
        raise ValueError(policy)

    stop = sl
    locked = 0.0          # R already banked from a partial
    done = False
    for c in candles:
        if c["low"] <= stop:
            r = (stop - entry) / risk
            frac_left = 1.0 - part_frac if done else 1.0
            return ("stop" if stop <= sl else "trail/be",
                    locked + r * frac_left - fee_r(entry, risk)
                    - fee_r(entry, risk, part_frac if done else 0.0))
        if c["high"] >= tp:
            r = (tp - entry) / risk
            frac_left = 1.0 - part_frac if done else 1.0
            return ("target",
                    locked + r * frac_left - fee_r(entry, risk)
                    - fee_r(entry, risk, part_frac if done else 0.0))
        if not done and part_r is not None and c["high"] >= entry + part_r * risk:
            done = True
            locked = part_frac * part_r
            stop = entry
        if done and trail_r is not None \
                and c["high"] >= entry + trail_r * risk:
            stop = max(stop, c["high"] - trail_gap * risk)
        if done and c["low"] <= stop:
            r = (stop - entry) / risk
            return ("trail/be", locked + r * (1.0 - part_frac)
                    - fee_r(entry, risk)
                    - fee_r(entry, risk, part_frac))
    last = candles[-1]["close"] if candles else entry
    r = (last - entry) / risk
    return ("expired", r - fee_r(entry, risk))


POLICIES = ["current", "new", "p075_50_t15", "p1_50_t15",
            "no_partial", "time_12"]


def bstock_set():
    url = ("https://www.binance.com/bapi/asset/v2/public/asset-service/"
           "product/get-products?includeEtf=true")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp).get("data") or []
        return {x["s"] for x in data if "bStocks" in (x.get("tags") or [])}
    except Exception:
        return set()


def main():
    only = {s.upper() for s in sys.argv[1].split(",")} if len(sys.argv) > 1 else None
    conn = sqlite3.connect("file:%s?mode=ro" % DB, uri=True)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM auto_orders WHERE status='closed' AND exit_price>0 "
        "AND sl>0 AND tp>0 ORDER BY closed_at")]
    if only:
        rows = [r for r in rows if r["symbol"] in only]
    results = {p: [] for p in POLICIES}
    equity = bstock_set()
    print("bStocks pairs seen in ledger: %d" % sum(
        1 for r in rows if r["symbol"] in equity))
    print("%-10s %6s %6s %6s %6s | %s" % (
        "symbol", "pnl", "hold", "R_act", "bars", "best policy"))
    for row in rows:
        start = calendar.timegm(time.strptime(row["opened_at"],
                                             "%Y-%m-%dT%H:%M:%SZ")) * 1000
        end = calendar.timegm(time.strptime(row["closed_at"],
                                           "%Y-%m-%dT%H:%M:%SZ")) * 1000
        end += 60_000
        candles = klines(row["symbol"], start, end)
        if len(candles) < 2:
            print("%-10s no candles" % row["symbol"])
            continue
        risk = row["entry"] - row["sl"]
        r_actual = (row["exit_price"] - row["entry"]) / risk
        best, best_r = None, -9
        for policy in POLICIES:
            out = simulate(candles, row["entry"], row["sl"], row["tp"], policy)
            if not out:
                continue
            results[policy].append((row["symbol"], out[0], out[1],
                                    row["symbol"] in equity))
            if out[1] > best_r:
                best, best_r = policy, out[1]
        hold = (end - start) / 3_600_000.0
        print("%-10s %6.2f %5.1fh %6.2f %6d | %s %.2fR" % (
            row["symbol"], row["pnl"], hold, r_actual, len(candles),
            best, best_r))

    print()
    print("%-12s %-8s %4s %6s %6s %6s %6s %6s" % (
        "policy", "class", "n", "win%", "avgR", "sumR", "avgW", "avgL"))
    for policy in POLICIES:
        rows_ = results[policy]
        if not rows_:
            continue
        for label, subset in (("all", rows_),
                              ("crypto", [x for x in rows_ if not x[3]]),
                              ("bstocks", [x for x in rows_ if x[3]])):
            if not subset:
                continue
            rs = [r for _, _, r, _ in subset]
            wins = [r for r in rs if r > 0.02]
            losses = [r for r in rs if r < -0.02]
            print("%-12s %-8s %4d %6.1f %6.3f %6.2f %6.2f %6.2f" % (
                policy, label, len(rs), 100.0 * len(wins) / len(rs),
                sum(rs) / len(rs), sum(rs),
                sum(wins) / len(wins) if wins else 0,
                sum(losses) / len(losses) if losses else 0))


if __name__ == "__main__":
    main()

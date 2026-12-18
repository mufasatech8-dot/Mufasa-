#!/usr/bin/env python3
"""Daily / weekly scorecard for the Mufasa paper desks.

Reads only local sqlite files and the agent-lab snapshot; never touches live
trading, never prints credentials. Writes a markdown file to logs/reports/.
"""
import json
import os
import sqlite3
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN_DATA = ROOT / "data"
SOLO = Path.home() / "mufasa-signals-solo"
SOLO_DATA = SOLO / "data"
LAB = Path.home() / "agent-lab"
REPORTS = ROOT / "logs" / "reports"


def iso_now():
    return datetime.now(timezone.utc)


def read_db(path, query, args=()):
    if not path.exists():
        return []
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(query, args)]
        con.close()
        return rows
    except sqlite3.Error:
        return []


def price(symbol):
    try:
        url = "https://api.binance.com/api/v3/ticker/price?symbol=" + symbol
        with urllib.request.urlopen(url, timeout=6) as res:
            return float(json.load(res)["price"])
    except Exception:
        return 0.0


def money(x):
    return f"{x:+,.2f}" if x else "0.00"


def pct(wins, n):
    return f"{100.0 * wins / n:.1f}%" if n else "–"


def stats(rows, pnl_key="pnl"):
    closed = [r for r in rows if r.get(pnl_key) is not None]
    pn = [float(r[pnl_key]) for r in closed]
    wins = [x for x in pn if x > 0]
    losses = [x for x in pn if x <= 0]
    return {
        "n": len(pn),
        "wins": len(wins),
        "win_rate": pct(len(wins), len(pn)),
        "pnl": sum(pn),
        "avg_win": sum(wins) / len(wins) if wins else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "best": max(pn) if pn else 0.0,
        "worst": min(pn) if pn else 0.0,
    }


def main_section(since_iso):
    lines = []
    auto = read_db(MAIN_DATA / "auto.db", "select * from auto_state where id=1")
    auto = auto[0] if auto else {}
    now = iso_now().timestamp()
    armed = bool(auto.get("armed_until") and auto["armed_until"] > now)
    day_orders = read_db(MAIN_DATA / "auto.db",
                         "select * from auto_orders where opened_at >= ?", (since_iso,))
    open_auto = read_db(MAIN_DATA / "auto.db",
                        "select * from auto_orders where status='open'")
    s = stats(day_orders)
    lines.append("### Main Mufasa — auto paper")
    lines.append(f"- State: **{'ARMED' if armed else 'disarmed'}** · mode {auto.get('mode', 'paper')}"
                 f" · day trades {auto.get('day_trades', 0)} · day PnL {money(auto.get('day_pnl') or 0)}"
                 f" · consecutive losses {auto.get('consecutive_losses', 0)}")
    lines.append(f"- Window: {s['n']} closed · win {s['win_rate']} · PnL {money(s['pnl'])}"
                 f" · avg win {money(s['avg_win'])} / avg loss {money(s['avg_loss'])}")
    if open_auto:
        for row in open_auto:
            mark = price(row["symbol"]) or row["entry"]
            upnl = (mark - row["entry"]) * row["qty"]
            lines.append(f"- OPEN {row['symbol']} {row['qty']:g} @ {row['entry']:g}"
                         f" · mark {mark:g} · unrealized {money(upnl)}")

    acc = read_db(MAIN_DATA / "paper.db", "select * from paper_account where id=1")
    acc = acc[0] if acc else {}
    positions = read_db(MAIN_DATA / "paper.db", "select * from paper_positions")
    value = upnl = 0.0
    for p in positions:
        mark = price(p["symbol"]) or p["avg_price"]
        value += mark * p["qty"]
        upnl += (mark - p["avg_price"]) * p["qty"]
    cash = float(acc.get("cash") or 0)
    start = float(acc.get("start_cash") or 1000)
    orders = read_db(MAIN_DATA / "paper.db",
                     "select * from paper_orders where created_at >= ?", (since_iso,))
    life = read_db(MAIN_DATA / "paper.db", "select * from paper_orders")
    ls = stats(life)
    ws = stats(orders)
    lines.append("")
    lines.append("### Main Mufasa — manual paper desk")
    lines.append(f"- Equity **{cash + value:,.2f}** (start {start:,.0f}) · cash {cash:,.2f}"
                 f" · open value {value:,.2f} · unrealized {money(upnl)}")
    lines.append(f"- Window: {ws['n']} orders · win {ws['win_rate']} · realized {money(ws['pnl'])}"
                 f" · lifetime {ls['n']} orders · realized {money(ls['pnl'])}")
    if positions:
        for p in positions:
            mark = price(p["symbol"]) or p["avg_price"]
            lines.append(f"- OPEN {p['symbol']} {p['qty']:g} @ {p['avg_price']:g}"
                         f" · mark {mark:g} · unrealized {money((mark - p['avg_price']) * p['qty'])}")
    return lines


def solo_section(since_iso):
    lines = ["### Signals Solo"]
    active = read_db(SOLO_DATA / "signals.db",
                     "select symbol, timeframe, strategy, entry, sl, tp1, confidence, created_at"
                     " from signals where status='active' order by created_at desc")
    new = read_db(SOLO_DATA / "signals.db",
                  "select status, count(*) n from signals where created_at >= ? group by status",
                  (since_iso,))
    lines.append("- Active signals: " + (", ".join(
        f"**{a['symbol']}** {a['timeframe']} {a['strategy']} entry {a['entry']:g}"
        f" SL {a['sl']:g} TP1 {a['tp1']:g} conf {a['confidence']}" for a in active) or "koi nahi"))
    lines.append("- New in window: " + (", ".join(f"{r['status']} {r['n']}" for r in new) or "0"))
    acc = read_db(SOLO_DATA / "paper.db", "select * from paper_account where id=1")
    acc = acc[0] if acc else {}
    positions = read_db(SOLO_DATA / "paper.db", "select * from paper_positions")
    value = upnl = 0.0
    for p in positions:
        mark = price(p["symbol"]) or p["avg_price"]
        value += mark * p["qty"]
        upnl += (mark - p["avg_price"]) * p["qty"]
    cash = float(acc.get("cash") or 0)
    orders = read_db(SOLO_DATA / "paper.db",
                     "select * from paper_orders where created_at >= ?", (since_iso,))
    ws = stats(orders)
    modes = read_db(SOLO_DATA / "paper.db",
                    "select mode, count(*) n from paper_orders group by mode")
    lines.append(f"- Paper equity **{cash + value:,.2f}** · cash {cash:,.2f}"
                 f" · unrealized {money(upnl)} · window {ws['n']} orders {money(ws['pnl'])}")
    lines.append("- Orders by mode: " + (", ".join(f"{m['mode']} {m['n']}" for m in modes) or "0")
                 + " · live locked")
    return lines


def lab_section():
    path = LAB / "data" / "snapshot.json"
    if not path.exists():
        return ["### Agent Lab", "- snapshot nahi mila"]
    try:
        snap = json.loads(path.read_text())
    except Exception:
        return ["### Agent Lab", "- snapshot parh nahi saka"]
    lines = ["### Agent Lab (read-only)", f"- Overall **{snap.get('overall')}**"
             f" ({snap.get('grade')}) · assessed {snap.get('computedAt')}"]
    for d in snap.get("desks") or []:
        lines.append(f"- {d.get('id')}: score {d.get('score')} · equity {d.get('equity')}"
                     f" · trades {d.get('trades')} · win {d.get('winRate')}% · pnl {money(float(d.get('pnl') or 0))}")
    highs = [f for f in snap.get("findings") or [] if f.get("severity") == "high"]
    lines.append(f"- High findings: {len(highs)}" + ("".join(
        f" · {f.get('agentId')}" for f in highs)))
    return lines


def health_section():
    log = ROOT / "logs" / "monitor.log"
    if not log.exists():
        return []
    last = log.read_text(errors="replace").strip().splitlines()[-1:]
    return ["### Health", "- " + (last[0] if last else "monitor log khali")]


def build(mode):
    days = 7 if mode == "weekly" else 1
    since = (iso_now() - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    label = "Weekly scorecard" if mode == "weekly" else "Daily report"
    lines = [f"# {label} — {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             f"_window: pichhle {days * 24} ghante · paper only · live locked_", ""]
    lines += health_section() + [""]
    lines += main_section(since) + [""]
    lines += solo_section(since) + [""]
    lines += lab_section() + [""]
    lines.append("_Note: expectancy = avg win vs avg loss; 30 trades se pehle faisla na karein._")
    return "\n".join(lines) + "\n"


def main():
    mode = "weekly" if "--weekly" in sys.argv else "daily"
    text = build(mode)
    REPORTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    out = REPORTS / f"scorecard-{mode}-{stamp}.md"
    out.write_text(text)
    print(text)
    print(f"[scorecard] saved {out}")


if __name__ == "__main__":
    main()

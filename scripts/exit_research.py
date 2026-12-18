"""Offline exit-strategy comparison on cached 15m crypto candles.

Unlike signal_engine.backtest this keeps the entry rules fixed and swaps only
the exit logic, so win-rate/expectancy differences come from the exits alone.
Run from the project root: python3 scripts/exit_research.py
"""
from __future__ import annotations

import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from signal_engine.config import load_config
from signal_engine.data import load_candles
from signal_engine.engine import strategy_params_for
from signal_engine.sessions import market_open, session_key
from signal_engine.strategies import build_strategy

FEE_BPS = 18.0          # 10 bps fee + 8 bps slippage, per side
CONFIDENCE = 65.0
MAX_HOLD = 48


def _fee_r(entry, risk):
    return (FEE_BPS / 10_000.0) * 2.0 * (entry / risk)


def _enter_ok(draft):
    risk = draft.entry - draft.sl
    reward = draft.tp1 - draft.entry
    if risk <= 0 or reward <= 0:
        return False
    if reward / risk < 1.0 or reward / draft.entry < 0.008:
        return False
    return draft.confidence >= CONFIDENCE


def simulate(candles, index, draft, variant):
    entry, sl, tp = draft.entry, draft.sl, draft.tp1
    risk = entry - sl
    fee_r = _fee_r(entry, risk)
    extra_r = 0.0
    stop = sl
    be_done = False
    partial = 0.0
    last = min(len(candles) - 1, index + MAX_HOLD)
    hold = 16 if variant == "time_16" else MAX_HOLD

    for cursor in range(index + 1, last + 1):
        candle = candles[cursor]
        if candle.low <= stop:
            r = (stop - entry) / risk - fee_r
            return ("be" if stop == entry else "stop",
                    r + partial - extra_r)
        if candle.high >= tp:
            return ("target", (tp - entry) / risk - fee_r + partial
                    - extra_r)
        if variant == "min_roi":
            unreal = (candle.close - entry) / risk
            if unreal >= 0.6:
                return ("roi", unreal - fee_r)
        if variant in ("be_1r", "trail_1r", "partial_1r", "partial_trail") \
                and not be_done and candle.high >= entry + risk:
            be_done = True
            if variant in ("partial_1r", "partial_trail"):
                partial = 0.5 * 1.0
                extra_r = fee_r / 4.0  # extra half-side fee for the scale-out
                stop = entry
            elif variant == "be_1r":
                stop = entry
        if variant == "partial_075" and not be_done \
                and candle.high >= entry + 0.75 * risk:
            be_done = True
            partial = 0.5 * 0.75
            extra_r = fee_r / 4.0
            stop = entry
        if variant in ("trail_1r", "partial_trail") and be_done:
            stop = max(stop, candle.high - risk)
        if cursor - index >= hold:
            break

    last_c = candles[min(last, len(candles) - 1)]
    r = (last_c.close - entry) / risk - fee_r + partial - extra_r
    return ("expired", r)


def run(symbols, variants):
    cfg = load_config()
    stats = {v: [] for v in variants}
    scanned = 0
    for path in symbols:
        name = os.path.basename(path)
        symbol = name.split("_")[0]
        try:
            candles, _ = load_candles("crypto", symbol, "15m", 1500,
                                      cfg["cache_dir"], offline=True)
        except Exception:
            continue
        if len(candles) < 120:
            continue
        scanned += 1
        strategy = build_strategy(
            "crypto", "trend_breakout",
            strategy_params_for(cfg, "crypto"))
        start = max(strategy.warmup(), 1)
        for index in range(start, len(candles) - 1):
            if not market_open("crypto", candles[index].ts):
                continue
            draft = strategy.evaluate(candles, index)
            if not draft or not draft.valid() or not _enter_ok(draft):
                continue
            for variant in variants:
                outcome, r = simulate(candles, index, draft, variant)
                stats[variant].append((outcome, r))
    return scanned, stats


def report(scanned, stats):
    print("symbols scanned: %d" % scanned)
    print("%-10s %6s %7s %7s %6s %6s" %
          ("variant", "trades", "win%", "avgR", "PF", "maxDD"))
    for variant, rows in stats.items():
        if not rows:
            print("%-10s no trades" % variant)
            continue
        rs = [r for _, r in rows]
        wins = sum(1 for r in rs if r > 0)
        gross_w = sum(r for r in rs if r > 0)
        gross_l = abs(sum(r for r in rs if r < 0))
        equity = peak = worst = 0.0
        for r in rs:
            equity += r
            peak = max(peak, equity)
            worst = min(worst, equity - peak)
        pf = (gross_w / gross_l) if gross_l else float("inf")
        print("%-10s %6d %7.1f %7.3f %6.2f %6.1f" %
              (variant, len(rs), 100.0 * wins / len(rs),
               sum(rs) / len(rs), pf, worst))
        counts = {}
        for outcome, _ in rows:
            counts[outcome] = counts.get(outcome, 0) + 1
        print("  outcomes: " + ", ".join(
            "%s %d" % (k, counts[k]) for k in sorted(counts)))


if __name__ == "__main__":
    paths = sorted(glob.glob(
        os.path.join(load_config()["cache_dir"], "crypto", "*_15m.json")))
    if len(sys.argv) > 1:
        keep = {s.upper() for s in sys.argv[1].split(",")}
        paths = [p for p in paths
                 if os.path.basename(p).split("_")[0] in keep]
    variants = ["base", "be_1r", "trail_1r", "partial_1r", "partial_trail",
                "partial_075", "min_roi", "time_16"]
    t0 = time.time()
    scanned, stats = run(paths, variants)
    report(scanned, stats)
    print("elapsed %.1fs" % (time.time() - t0))

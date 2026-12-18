"""High-win-rate strategy lab on cached crypto candles.

Compares four candidate setups (mean reversion, trend pullback, sweep
reversal) across TP/SL grids and two cost models. Entries are simulated at
the signal bar close; a bar touching both stop and target counts as a stop.
Run from the project root: python3 scripts/strategy_lab.py [15m|1h]
"""
from __future__ import annotations

import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from signal_engine.config import load_config
from signal_engine.data import load_candles
from signal_engine.indicators import atr, ema, rsi
from signal_engine.models import Candle


def _load(paths, timeframe):
    """Yield (symbol, candles); 4h is aggregated from the 1h cache."""
    cfg = load_config()
    for path in paths:
        symbol = os.path.basename(path).split("_")[0]
        base = "1h" if timeframe == "4h" else timeframe
        try:
            candles, _ = load_candles("crypto", symbol, base, 1500,
                                      cfg["cache_dir"], offline=True)
        except Exception:
            continue
        if timeframe == "4h":
            agg = []
            for k in range(0, len(candles) - 3, 4):
                group = candles[k:k + 4]
                agg.append(Candle(
                    ts=group[0].ts, open=group[0].open,
                    high=max(c.high for c in group),
                    low=min(c.low for c in group),
                    close=group[-1].close,
                    volume=sum(c.volume for c in group)))
            candles = agg
        if len(candles) < 260:
            continue
        yield symbol, candles

MAX_HOLD = 48
GRID = [(0.75, 1.0), (1.0, 1.0), (1.0, 1.5), (0.75, 2.0),
        (1.5, 1.0), (1.5, 1.5), (1.0, 2.0), (2.0, 1.5), (0.5, 2.0)]
MANAGED_GRID = [(2.0, 0.5, 0.7, 1.5), (2.0, 0.5, 0.8, 1.5),
                (2.0, 0.4, 0.7, 1.5), (2.0, 0.6, 0.7, 1.5),
                (2.0, 0.5, 0.7, 1.0), (2.0, 0.5, 0.7, 2.0),
                (1.75, 0.5, 0.7, 1.5), (2.25, 0.5, 0.7, 1.5),
                (2.0, 0.5, 0.6, 1.5), (1.5, 0.5, 0.7, 1.5)]


def _sma_std(values, period):
    out = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = values[i - period + 1:i + 1]
        mean = sum(window) / period
        var = sum((v - mean) ** 2 for v in window) / period
        out[i] = (mean, var ** 0.5)
    return out


def _rolling_low(lows, period):
    out = [None] * len(lows)
    for i in range(period, len(lows)):
        out[i] = min(lows[i - period:i])
    return out


def signals(name, candles):
    closes = [c.close for c in candles]
    lazy = {"i": 0}

    def get(key, fn):
        if key not in lazy:
            lazy[key] = fn()
        return lazy[key]

    if name == "mr_bb":
        bb = get("bb", lambda: _sma_std(closes, 20))
        r2 = get("rsi2", lambda: rsi(closes, 2))
        e200 = get("ema200", lambda: ema(closes, 200))
        out = []
        for i in range(201, len(candles)):
            band, fast, trend = bb[i], r2[i], e200[i]
            if not band or fast is None or trend is None:
                continue
            mean, sd = band
            if candles[i].close < mean - 2.0 * sd and fast <= 10 \
                    and candles[i].close > trend:
                out.append(i)
        return out
    if name == "mr_rsi":
        r14 = get("rsi14", lambda: rsi(closes, 14))
        e200 = get("ema200", lambda: ema(closes, 200))
        out = []
        for i in range(201, len(candles)):
            if r14[i] is None or e200[i] is None:
                continue
            if r14[i] <= 32 and candles[i].close > e200[i]:
                out.append(i)
        return out
    if name == "pullback":
        e20 = get("ema20", lambda: ema(closes, 20))
        e50 = get("ema50", lambda: ema(closes, 50))
        r14 = get("rsi14", lambda: rsi(closes, 14))
        out = []
        for i in range(51, len(candles)):
            if None in (e20[i], e50[i], r14[i]):
                continue
            if e20[i] > e50[i] and candles[i].low <= e20[i] \
                    and candles[i].close > e20[i] and 40 <= r14[i] <= 62:
                out.append(i)
        return out
    if name == "sweep":
        lows = [c.low for c in candles]
        r14 = get("rsi14", lambda: rsi(closes, 14))
        prior = _rolling_low(lows, 20)
        out = []
        for i in range(21, len(candles)):
            if prior[i] is None or r14[i] is None:
                continue
            c = candles[i]
            if c.low < prior[i] and c.close > prior[i] and c.close > c.open \
                    and r14[i] <= 45:
                out.append(i)
        return out
    if name == "sweep_trend":
        lows = [c.low for c in candles]
        r14 = get("rsi14", lambda: rsi(closes, 14))
        e200 = get("ema200", lambda: ema(closes, 200))
        prior = _rolling_low(lows, 20)
        out = []
        for i in range(201, len(candles)):
            if prior[i] is None or r14[i] is None or e200[i] is None:
                continue
            c = candles[i]
            if c.low < prior[i] and c.close > prior[i] and c.close > c.open \
                    and r14[i] <= 45 and c.close > e200[i]:
                out.append(i)
        return out
    raise ValueError(name)


def simulate(candles, i, sl_mult, tp_mult, fee_bps, atr_series=None):
    av = (atr_series[i] if atr_series is not None
          else atr(candles, 14)[i])
    if not av or av <= 0:
        return None
    entry = candles[i].close
    risk = av * sl_mult
    sl, tp = entry - risk, entry + av * tp_mult
    fee_r = (fee_bps / 10_000.0) * 2.0 * (entry / risk)
    last = min(len(candles) - 1, i + MAX_HOLD)
    for j in range(i + 1, last + 1):
        c = candles[j]
        if c.low <= sl:
            return j, -1.0 - fee_r
        if c.high >= tp:
            return j, (tp - entry) / risk - fee_r
    return last, (candles[last].close - entry) / risk - fee_r


def run(paths, timeframe, fee_bps):
    results = {}
    for symbol, candles in _load(paths, timeframe):
        atr_series = atr(candles, 14)
        for name in ("mr_bb", "mr_rsi", "pullback", "sweep"):
            idle = signals(name, candles)
            if not idle:
                continue
            for idx in idle:
                for tp_mult, sl_mult in GRID:
                    key = (name, tp_mult, sl_mult)
                    results.setdefault(key, []).append(
                        (candles, idx, atr_series))
    return results


def sim_managed(candles, i, atr_series, sl_mult, part_r, part_frac,
                trail_r, fee_bps):
    av = atr_series[i]
    if not av or av <= 0:
        return None
    entry = candles[i].close
    risk = av * sl_mult
    stop = entry - risk
    tp = entry + 3.0 * av
    fee_r = (fee_bps / 10_000.0) * 2.0 * (entry / risk)
    partial = 0.0
    be = False
    last = min(len(candles) - 1, i + 96)
    for j in range(i + 1, last + 1):
        c = candles[j]
        if c.low <= stop:
            return j, (stop - entry) / risk - fee_r + partial
        if c.high >= tp:
            return j, (tp - entry) / risk - fee_r + partial
        if not be and c.high >= entry + part_r * risk:
            be = True
            partial = part_frac * part_r
            stop = entry
        if be:
            stop = max(stop, c.high - trail_r * risk)
    return last, (candles[last].close - entry) / risk - fee_r + partial


def managed_run(paths, timeframe, setups):
    rows = {}
    for symbol, candles in _load(paths, timeframe):
        atr_series = atr(candles, 14)
        for name in setups:
            for idx in signals(name, candles):
                for sl_mult, part_r, part_frac, trail_r in MANAGED_GRID:
                    rows.setdefault(
                        (name, sl_mult, part_r, part_frac, trail_r),
                        []).append((candles, idx, atr_series))
    return rows


def managed_stats(rows, fee_bps):
    out = {}
    for key, entries in rows.items():
        rs = []
        for candles, idx, atr_series in entries:
            sim = sim_managed(candles, idx, atr_series, key[1], key[2],
                              key[3], key[4], fee_bps)
            if sim:
                rs.append(sim[1])
        if not rs:
            continue
        wins = sum(1 for r in rs if r > 0)
        gross_w = sum(r for r in rs if r > 0)
        gross_l = abs(sum(r for r in rs if r < 0))
        out[key] = {"trades": len(rs), "wr": 100.0 * wins / len(rs),
                    "avg_r": sum(rs) / len(rs),
                    "pf": (gross_w / gross_l) if gross_l else float("inf")}
    return out


def stats(rows, fee_bps):
    out = {}
    for (name, tp_mult, sl_mult), entries in rows.items():
        rs = []
        for candles, idx, atr_series in entries:
            sim = simulate(candles, idx, sl_mult, tp_mult, fee_bps,
                           atr_series)
            if sim:
                rs.append(sim[1])
        if not rs:
            continue
        wins = sum(1 for r in rs if r > 0)
        gross_w = sum(r for r in rs if r > 0)
        gross_l = abs(sum(r for r in rs if r < 0))
        out[(name, tp_mult, sl_mult)] = {
            "trades": len(rs),
            "wr": 100.0 * wins / len(rs),
            "avg_r": sum(rs) / len(rs),
            "pf": (gross_w / gross_l) if gross_l else float("inf"),
        }
    return out


if __name__ == "__main__":
    timeframe = sys.argv[1] if len(sys.argv) > 1 else "15m"
    cfg = load_config()
    cache_tf = "1h" if timeframe == "4h" else timeframe
    paths = sorted(glob.glob(
        os.path.join(cfg["cache_dir"], "crypto", "*_%s.json" % cache_tf)))
    for arg in sys.argv[2:]:
        if arg.startswith("--symbols="):
            keep = {s.strip().upper() for s in arg.split("=", 1)[1].split(",")}
            paths = [p for p in paths
                     if os.path.basename(p).split("_")[0] in keep]
    if "--managed" in sys.argv:
        print("managed exits · %s · %d symbols" % (timeframe, len(paths)))
        rows = managed_run(paths, timeframe, ("sweep_trend",))
        for fee in (18.0, 10.5):
            print("\n-- %.1f bps/side --" % fee)
            ranked = sorted(managed_stats(rows, fee).items(),
                            key=lambda kv: -kv[1]["wr"])
            print("%-9s %4s %4s %4s %4s %6s %6s %6s %6s" %
                  ("setup", "slATR", "partR", "frac", "trail", "trades",
                   "win%", "avgR", "PF"))
            for (name, sl_mult, part_r, frac, trail_r), m in ranked[:10]:
                print("%-9s %4.1f %4.2f %4.2f %4.1f %6d %6.1f %6.3f %6.2f" %
                      (name, sl_mult, part_r, frac, trail_r, m["trades"],
                       m["wr"], m["avg_r"], m["pf"]))
        raise SystemExit(0)
    print("timeframe %s · %d symbols · 18 bps/side" % (timeframe, len(paths)))
    rows = run(paths, timeframe, 18.0)
    base = stats(rows, 18.0)
    ranked = sorted(base.items(), key=lambda kv: -kv[1]["wr"])
    print("%-9s %5s %5s %6s %6s %6s %6s" %
          ("setup", "tpATR", "slATR", "trades", "win%", "avgR", "PF"))
    for (name, tp_mult, sl_mult), m in ranked[:14]:
        print("%-9s %5.2f %5.2f %6d %6.1f %6.3f %6.2f" %
              (name, tp_mult, sl_mult, m["trades"], m["wr"],
               m["avg_r"], m["pf"]))
    print("\n-- same setups at 10.5 bps/side (maker fills) --")
    cheap = stats(rows, 10.5)
    cheap_ranked = sorted(cheap.items(), key=lambda kv: -kv[1]["wr"])
    for (name, tp_mult, sl_mult), m in cheap_ranked[:8]:
        print("%-9s %5.2f %5.2f %6d %6.1f %6.3f %6.2f" %
              (name, tp_mult, sl_mult, m["trades"], m["wr"],
               m["avg_r"], m["pf"]))

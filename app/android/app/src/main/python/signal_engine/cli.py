from __future__ import annotations

import argparse
import json
import sys

from .api import serve
from .backtest import run_backtest
from .config import load_config
from .data import load_candles
from .data.base import DataError
from .engine import (DEFAULT_TIMEFRAME, DEFAULT_MAX_HOLD, scan,
                     strategy_params_for)
from .models import MARKETS
from .runner import run_forever, run_once
from .store import list_signals
from .strategies import DEFAULT_BY_MARKET, REGISTRY, build_strategy
from .telegram import deliver_pending


def _symbols(value: str) -> list:
    return [part.strip().upper() for part in value.split(",") if part.strip()]


def _common(parser):
    parser.add_argument("--market", required=True, choices=MARKETS)
    parser.add_argument("--symbols", required=True,
                        help="comma separated, e.g. BTCUSDT,ETHUSDT")
    parser.add_argument("--timeframe", default=None,
                        help="1m, 5m, 15m, 30m, 1h, 1d (default per market)")
    parser.add_argument("--offline", action="store_true",
                        help="use the disk cache, no network")
    parser.add_argument("--config", default=None, help="config JSON path")


def cmd_backtest(args) -> int:
    cfg = load_config(args.config)
    timeframe = args.timeframe or DEFAULT_TIMEFRAME[args.market]
    min_confidence = (args.min_confidence if args.min_confidence is not None
                      else float(cfg.get("min_confidence", 55.0)))
    fee_bps = args.fee_bps if args.fee_bps is not None else float(cfg.get("fee_bps", 0.0))
    max_hold = args.max_hold or DEFAULT_MAX_HOLD[args.market]

    results = []
    for symbol in _symbols(args.symbols):
        candles, source = load_candles(
            args.market, symbol, timeframe, args.limit,
            cfg["cache_dir"], offline=args.offline,
        )
        params = strategy_params_for(cfg, args.market, args.strategy)
        if args.side:
            params = dict(params)
            params["direction"] = args.side
        strategy = build_strategy(args.market, args.strategy, params)
        if args.side == "short" and "direction" not in strategy.defaults:
            raise ValueError("%s is long-only; use --strategy v4_scalp for shorts"
                             % strategy.name)
        result = run_backtest(
            candles, strategy, args.market, symbol, timeframe,
            min_confidence=min_confidence, target=args.target,
            max_hold=max_hold, fee_bps=fee_bps, source=source,
        )
        results.append(result)
        if not args.json:
            print(result.summary())

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    return 0


def cmd_scan(args) -> int:
    cfg = load_config(args.config)
    timeframe = args.timeframe or DEFAULT_TIMEFRAME[args.market]
    signals = scan(
        args.market, _symbols(args.symbols), timeframe, limit=args.limit,
        strategy_name=args.strategy, min_confidence=args.min_confidence,
        offline=args.offline, drop_last=not args.keep_last,
        write=not args.no_write, config=cfg,
        lookback_bars=args.lookback,
    )
    if args.json:
        print(json.dumps(signals, indent=2))
        return 0
    if not signals:
        print("No signals.")
        return 0
    for item in signals:
        print("%s %-8s %-8s entry %s sl %s tp1 %s tp2 %s rr %.2f conf %.1f  [%s]"
              % (item["created_at"], item["symbol"], item["market"],
                 item["entry"], item["sl"], item["tp1"], item["tp2"],
                 item["rr"], item["confidence"], item["source"]))
    return 0


def cmd_signals(args) -> int:
    cfg = load_config(args.config)
    rows = list_signals(cfg["db_path"], limit=args.limit, status=args.status,
                        market=args.market,
                        undelivered=args.undelivered)
    if args.json:
        print(json.dumps(rows, indent=2))
        return 0
    if not rows:
        print("No stored signals.")
        return 0
    for row in rows:
        print("%s %-8s %-6s %-6s entry %-10s sl %-10s tp1 %-10s status %s%s"
              % (row["created_at"], row["symbol"], row["market"],
                 row["timeframe"], row["entry"], row["sl"], row["tp1"],
                 row["status"], "" if row["delivered_at"] else " (pending)"))
    return 0


def cmd_cache(args) -> int:
    cfg = load_config(args.config)
    timeframe = args.timeframe or DEFAULT_TIMEFRAME[args.market]
    for symbol in _symbols(args.symbols):
        candles, source = load_candles(
            args.market, symbol, timeframe, args.limit,
            cfg["cache_dir"], offline=False,
        )
        print("%s %s %s: %d candles (%s)"
              % (args.market, symbol, timeframe, len(candles), source))
    return 0


def cmd_serve(args) -> int:
    cfg = load_config(args.config)
    serve(cfg, host=args.host, port=args.port)
    return 0


def cmd_deliver(args) -> int:
    cfg = load_config(args.config)
    result = deliver_pending(cfg, limit=args.limit)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("telegram %s: sent %d, failed %d"
              % (result["status"], result["sent"], result["failed"]))
        for error in result["errors"]:
            print("  %s: %s" % (error["id"], error["error"]))
    return 0 if result["status"] in ("ok", "disabled", "unconfigured") else 1


def cmd_bot(args) -> int:
    cfg = load_config(args.config)
    if args.once:
        summary = run_once(cfg, offline=args.offline, dry_run=args.dry_run,
                           out=(lambda _: None) if args.json else print)
        if args.json:
            print(json.dumps(summary, indent=2))
        return 0
    run_forever(cfg, interval=args.interval, offline=args.offline,
                dry_run=args.dry_run)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m signal_engine",
        description="Entry/SL/TP signal engine for stocks, crypto and forex.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    backtest = sub.add_parser("backtest", help="backtest a strategy on candles")
    _common(backtest)
    backtest.add_argument("--strategy", choices=sorted(REGISTRY),
                          help="default: %s" % ", ".join(
                              "%s=%s" % pair for pair in DEFAULT_BY_MARKET.items()))
    backtest.add_argument("--side", choices=("long", "short"),
                          help="trade side for sweep strategies (default long)")
    backtest.add_argument("--limit", type=int, default=1000,
                          help="number of candles (default 1000)")
    backtest.add_argument("--min-confidence", type=float, default=None)
    backtest.add_argument("--target", choices=("tp1", "tp2"), default="tp1")
    backtest.add_argument("--max-hold", type=int, default=None,
                          help="bars before a trade expires")
    backtest.add_argument("--fee-bps", type=float, default=None,
                          help="fee per side in basis points")
    backtest.add_argument("--json", action="store_true")
    backtest.set_defaults(func=cmd_backtest)

    scanner = sub.add_parser("scan", help="signals from the latest closed candle")
    _common(scanner)
    scanner.add_argument("--strategy", choices=sorted(REGISTRY))
    scanner.add_argument("--limit", type=int, default=300)
    scanner.add_argument("--lookback", type=int, default=1,
                         help="also check this many older closed bars (default 1)")
    scanner.add_argument("--min-confidence", type=float, default=None)
    scanner.add_argument("--keep-last", action="store_true",
                         help="use the last candle even if it may still be forming")
    scanner.add_argument("--no-write", action="store_true",
                         help="do not store signals in SQLite")
    scanner.add_argument("--json", action="store_true")
    scanner.set_defaults(func=cmd_scan)

    signals = sub.add_parser("signals", help="list stored signals")
    signals.add_argument("--limit", type=int, default=20)
    signals.add_argument("--status", choices=("active", "hit_tp1", "hit_tp2",
                                              "hit_sl", "expired"))
    signals.add_argument("--market", choices=MARKETS)
    signals.add_argument("--undelivered", action="store_true",
                         help="only signals not yet sent to Telegram")
    signals.add_argument("--json", action="store_true")
    signals.add_argument("--config", default=None)
    signals.set_defaults(func=cmd_signals)

    cache = sub.add_parser("cache", help="download candles into the disk cache")
    _common(cache)
    cache.add_argument("--limit", type=int, default=1000)
    cache.set_defaults(func=cmd_cache)

    server = sub.add_parser("serve", help="run the JSON API")
    server.add_argument("--config", default=None)
    server.add_argument("--host", default=None)
    server.add_argument("--port", type=int, default=None)
    server.set_defaults(func=cmd_serve)

    deliver = sub.add_parser("deliver", help="send pending signals to Telegram")
    deliver.add_argument("--config", default=None)
    deliver.add_argument("--limit", type=int, default=None)
    deliver.add_argument("--json", action="store_true")
    deliver.set_defaults(func=cmd_deliver)

    bot = sub.add_parser("bot", help="scan on a loop and deliver to Telegram")
    bot.add_argument("--config", default=None)
    bot.add_argument("--interval", type=int, default=None,
                     help="seconds between scans (default: config)")
    bot.add_argument("--offline", action="store_true")
    bot.add_argument("--dry-run", action="store_true",
                     help="scan and store, but do not send")
    bot.add_argument("--once", action="store_true", help="run a single cycle")
    bot.add_argument("--json", action="store_true")
    bot.set_defaults(func=cmd_bot)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (DataError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

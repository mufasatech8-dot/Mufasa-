from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from .config import load_config
from .data import load_candles
from .data.base import DataError
from .models import MARKETS, Signal
from .sessions import market_open, session_key
from .store import has_session_signal, save_signal
from .strategies import DEFAULT_BY_MARKET, build_strategy
from .universe import resolve_crypto_symbols

DEFAULT_MAX_HOLD = {"crypto": 96, "forex": 40, "stocks": 24}
DEFAULT_TIMEFRAME = {"crypto": "15m", "forex": "15m", "stocks": "5m"}


def _iso(ts_ms: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts_ms / 1000))


def strategy_params_for(cfg: dict, market: str,
                        strategy_name: Optional[str] = None) -> dict:
    """Return params for one market or one strategy.

    ``strategy_params`` supports a flat dict (applied to every market),
    per-market dicts like ``{"crypto": {..}, "forex": {..}}`` or a
    strategy-named section like ``{"v4_scalp": {..}}``. A strategy section
    wins over the market section so short-timeframe tuning cannot leak into
    the sweep strategy (and vice versa).
    """
    raw = cfg.get("strategy_params") or {}
    if not raw:
        return {}
    if any(isinstance(value, dict) for value in raw.values()):
        if strategy_name and isinstance(raw.get(strategy_name), dict):
            return dict(raw[strategy_name])
        return dict(raw.get(market) or {})
    return dict(raw)


def _load_many(market, symbols, timeframe, limit, cache_dir, offline, workers):
    """Yield ``(symbol, candles, source, error)`` for every symbol.

    Candles are fetched in parallel so a 400-coin universe finishes in about a
    minute instead of one timeout at a time; evaluation stays in one thread.
    """
    def one(symbol):
        try:
            candles, source = load_candles(
                market, symbol, timeframe, limit, cache_dir, offline=offline,
            )
            return symbol, candles, source, None
        except DataError as exc:
            return symbol, None, None, exc

    if workers <= 1 or len(symbols) <= 1:
        for symbol in symbols:
            yield one(symbol)
        return
    with ThreadPoolExecutor(max_workers=min(workers, len(symbols))) as pool:
        futures = [pool.submit(one, symbol) for symbol in symbols]
        for future in as_completed(futures):
            yield future.result()


def closed_candles(candles, timeframe: str, now_ms: int) -> list:
    """Keep only bars whose close time has passed.

    Yahoo returns the bar still being formed and, at the top of the hour, an
    extra partial point stamped with the current minute, so dropping just the
    last row still left a live bar in the scan.
    """
    return [c for c in candles if c.close_time(timeframe) <= now_ms]


def scan(market: str, symbols, timeframe: str, limit: int = 300,
         strategy_name: Optional[str] = None, params: Optional[dict] = None,
         min_confidence: Optional[float] = None, offline: bool = False,
         drop_last: bool = True, write: bool = True,
         config: Optional[dict] = None, lookback_bars: int = 1,
         dedupe_sessions: bool = True,
         max_age_minutes: Optional[float] = None,
         workers: int = 1, meta: Optional[dict] = None,
         progress=None) -> list:
    """Run the strategy on the latest closed candles.

    ``lookback_bars`` checks older closed bars too, so a setup that appeared
    between two scans is not missed. ``max_age_minutes`` drops setups whose
    bar closed too long ago (0 disables the check) so stale cached candles are
    never delivered as fresh signals. With ``dedupe_sessions`` at most one
    signal per symbol and session is kept, which matches the backtest rule.
    """
    cfg = config or load_config()
    if min_confidence is None:
        min_confidence = float(cfg.get("min_confidence", 55.0))
    if max_age_minutes is None:
        max_age_minutes = float((cfg.get("scan") or {}).get("max_age_minutes", 0))
    max_age_ms = int(max_age_minutes * 60_000) if max_age_minutes else 0
    now_ms = int(time.time() * 1000)

    resolved_name = strategy_name or DEFAULT_BY_MARKET.get(market)
    merged_params = strategy_params_for(cfg, market, resolved_name)
    if params:
        merged_params.update(params)
    strategy = build_strategy(market, strategy_name, merged_params)
    results = []
    lookback = max(1, int(lookback_bars))
    loaded = 0
    failures = []
    fetched = {}
    total = len(symbols)
    done = 0

    for symbol, candles, source, error in _load_many(
            market, symbols, timeframe, limit, cfg["cache_dir"], offline,
            workers):
        done += 1
        if error is not None:
            # One bad ticker must not stop a multi-symbol scan.
            failures.append("%s: %s" % (symbol, error))
        else:
            loaded += 1
            fetched[symbol] = (candles, source)
        if progress:
            try:
                progress(done, total, symbol)
            except Exception:
                pass

    for symbol in symbols:
        pair = fetched.get(symbol)
        if pair is None:
            continue
        candles, source = pair
        if drop_last:
            candles = closed_candles(candles, timeframe, now_ms)
        if len(candles) < 3:
            continue

        seen_sessions = set()
        start = max(strategy.warmup(), len(candles) - lookback)
        for index in range(len(candles) - 1, start - 1, -1):
            if not market_open(market, candles[index].ts):
                continue
            draft = strategy.evaluate(candles, index)
            if not draft or not draft.valid():
                continue
            if draft.confidence < min_confidence:
                continue

            candle = candles[index]
            if max_age_ms and now_ms - candle.close_time(timeframe) > max_age_ms:
                continue

            key = draft.session_key or session_key(market, candles[index].ts)
            if dedupe_sessions:
                if key in seen_sessions:
                    continue
                if has_session_signal(cfg["db_path"], market, symbol,
                                      timeframe, strategy.name, key):
                    continue

            signal = Signal(
                symbol=symbol,
                market=market,
                timeframe=timeframe,
                strategy=strategy.name,
                entry=draft.entry,
                sl=draft.sl,
                tp1=draft.tp1,
                tp2=draft.tp2,
                confidence=draft.confidence,
                created_at=_iso(candle.close_time(timeframe)),
                note=draft.note,
                side=draft.side,
            )
            payload = signal.to_dict()
            payload["source"] = source
            entry = (meta or {}).get(symbol) or {}
            payload["tags"] = ["new_listing"] if entry.get("new_listing") else []
            payload["new"] = save_signal(cfg["db_path"], payload) if write else False
            if write and not payload["new"]:
                continue
            if dedupe_sessions:
                seen_sessions.add(key)
            results.append(payload)

    if failures and not loaded:
        raise DataError("; ".join(failures))
    return results


def _market_specs(raw) -> list:
    """A market may hold one spec dict or a list of specs (e.g. 1h + 15m)."""
    if isinstance(raw, list):
        return [dict(item or {}) for item in raw]
    return [dict(raw or {})]


def market_spec(cfg: dict, market: str) -> dict:
    """Primary spec for a market — the one that carries universe settings."""
    raw = ((cfg.get("scan") or {}).get("markets") or {}).get(market)
    specs = _market_specs(raw)
    return specs[0] if specs else {}


def plan_scan(cfg: dict, offline: bool = False, refresh_universe: bool = False) -> list:
    """Resolve every configured market into ``(market, spec, symbols, meta)``.

    Universe keys (``all_symbols``, ``exclude``, ``max_symbols``) are inherited
    from the first spec of a market, so the 1h/15m sweeps keep the full pair
    list while a 5m scalp spec can override them with a small watchlist.
    """
    scan_cfg = cfg.get("scan") or {}
    plans = []
    for market, raw in (scan_cfg.get("markets") or {}).items():
        if market not in MARKETS:
            continue
        specs = _market_specs(raw)
        head = specs[0] if specs else {}
        for spec in specs:
            effective = dict(head)
            effective.update(spec)
            if market == "crypto":
                symbols, meta, _ = resolve_crypto_symbols(
                    effective, cfg["cache_dir"], offline=offline,
                    refresh=refresh_universe,
                )
            else:
                symbols = list(effective.get("symbols") or [])
                meta = None
            if not symbols:
                continue
            plans.append((market, effective, symbols, meta))
    return plans


def scan_configured(cfg: dict, lookback_bars: Optional[int] = None,
                    offline: bool = False, write: bool = True,
                    progress=None) -> list:
    """Scan every market listed in ``cfg["scan"]["markets"]``."""
    scan_cfg = cfg.get("scan") or {}
    default_lookback = int(scan_cfg.get("lookback_bars", 4))
    default_workers = max(1, int(scan_cfg.get("workers", 1)))
    plans = plan_scan(cfg, offline=offline)
    total = sum(len(symbols) for _, _, symbols, _ in plans)
    done = 0

    def bump(count, _total, symbol):
        nonlocal done
        done += 1
        if progress:
            progress(done, total, symbol)

    results = []
    for market, spec, symbols, meta in plans:
        timeframe = spec.get("timeframe") or DEFAULT_TIMEFRAME.get(market) or "15m"
        if lookback_bars is None:
            lookback = int(spec.get("lookback_bars", default_lookback))
        else:
            lookback = int(lookback_bars)
        results.extend(scan(
            market, symbols, timeframe,
            limit=int(spec.get("candles", 300)),
            strategy_name=spec.get("strategy"),
            offline=offline, write=write, config=cfg,
            lookback_bars=lookback,
            workers=max(1, int(spec.get("workers", default_workers))),
            meta=meta, progress=bump,
        ))
    results.sort(key=lambda item: item["created_at"], reverse=True)
    return results

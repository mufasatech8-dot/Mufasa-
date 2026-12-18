from __future__ import annotations

from ..models import MARKETS
from .base import DataError
from .binance import BinanceAdapter
from .cache import cache_path, read_cache, write_cache
from .yahoo import YahooAdapter


def adapter_for(market: str):
    if market == "crypto":
        return BinanceAdapter()
    if market in ("stocks", "forex"):
        return YahooAdapter(market)
    raise DataError("unknown market: %s (use one of %s)" % (market, ", ".join(MARKETS)))


def load_candles(market: str, symbol: str, timeframe: str, limit: int,
                 cache_dir: str, offline: bool = False):
    """Return (candles, source note).

    Online: fetch and refresh the disk cache; on a network error fall back to
    the cache. Offline: read the cache only.
    """
    adapter = adapter_for(market)
    resolved = adapter.normalize(symbol)
    path = cache_path(cache_dir, market, resolved, timeframe)

    if not offline:
        try:
            candles = adapter.fetch(resolved, timeframe, limit)
            write_cache(path, market, resolved, timeframe, candles)
            return candles, "%s (network)" % adapter.name
        except DataError as exc:
            cached = read_cache(path)
            if cached:
                return cached[-limit:], "cache (%s)" % exc
            raise DataError(
                "could not fetch %s %s %s and no cache at %s: %s"
                % (market, resolved, timeframe, path, exc)
            )

    cached = read_cache(path)
    if not cached:
        raise DataError(
            "offline mode needs a cache at %s; run the same command once online"
            % path
        )
    return cached[-limit:], "cache (offline)"

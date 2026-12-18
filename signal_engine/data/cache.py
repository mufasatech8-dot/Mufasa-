from __future__ import annotations

import json
import os
import tempfile
import time
from typing import Optional

from ..models import Candle


def cache_path(cache_dir: str, market: str, symbol: str, timeframe: str) -> str:
    safe = symbol.replace("/", "-").replace("=", "_")
    return os.path.join(cache_dir, market, "%s_%s.json" % (safe, timeframe))


def write_cache(path: str, market: str, symbol: str, timeframe: str,
                candles: list) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        "version": 1,
        "market": market,
        "symbol": symbol,
        "timeframe": timeframe,
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "candles": [[c.ts, c.open, c.high, c.low, c.close, c.volume] for c in candles],
    }
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_cache(path: str) -> Optional[list]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            payload = json.load(fh)
        rows = payload.get("candles") or []
        candles = [Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]),
                          float(r[4]), float(r[5])) for r in rows]
        return candles or None
    except (OSError, ValueError, TypeError, IndexError):
        return None

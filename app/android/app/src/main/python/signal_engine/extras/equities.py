from __future__ import annotations

import json
import os
import time
from typing import Optional

from ..data.base import DataError, http_json

PRODUCTS_URL = ("https://www.binance.com/bapi/asset/v2/public/asset-service/"
                "product/get-products?includeEtf=true")
CACHE_TTL = 6 * 3600
RETRY_TTL = 30 * 60
FALLBACK_TTL = 60

_MEM = {}


def parse_products(doc: dict) -> set:
    """Return Binance pairs tagged as bStocks (tokenized equities)."""
    out = set()
    for item in (doc or {}).get("data") or []:
        tags = item.get("tags") or []
        if "bStocks" not in tags:
            continue
        symbol = str(item.get("s") or "").upper()
        if symbol:
            out.add(symbol)
    return out


def _cache_path(cfg: dict) -> str:
    root = str(cfg.get("cache_dir") or "data/cache")
    return os.path.join(root, "bstocks.json")


def _read(path: str) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write(path: str, payload: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    os.replace(tmp, path)


def equity_symbols(cfg: dict, fetcher=None,
                   now: Optional[float] = None) -> tuple:
    """(symbols, source) where source is fetch/cache/stale/none.

    Tokenized-equity pairs are driven by the underlying stock session, so
    stop gaps overnight; the auto executor should not trade them unless the
    user explicitly opts in. Failures fall back to the last good cache.
    """
    now = time.time() if now is None else now
    path = _cache_path(cfg)
    hit = _MEM.get(path)
    if hit and now < hit[0]:
        return hit[1], hit[2]
    cached = _read(path)
    if cached:
        age = max(0.0, now - float(cached.get("at") or 0))
        ttl = CACHE_TTL if cached.get("ok") else RETRY_TTL
        if age < ttl:
            symbols = {str(item).upper() for item in cached.get("symbols") or []}
            _MEM[path] = (now + 600, symbols, "cache")
            return symbols, "cache"
    try:
        fetch = fetcher or (lambda: http_json(PRODUCTS_URL, timeout=8,
                                              retries=0))
        symbols = parse_products(fetch())
        if not symbols:
            raise DataError("product feed had no bStocks rows")
        _write(path, {"at": now, "ok": True, "symbols": sorted(symbols)})
        _MEM[path] = (now + CACHE_TTL, symbols, "fetch")
        return symbols, "fetch"
    except Exception:
        if cached:
            symbols = {str(item).upper()
                       for item in cached.get("symbols") or []}
            _MEM[path] = (now + RETRY_TTL, symbols, "stale")
            return symbols, "stale"
        _write(path, {"at": now, "ok": False, "symbols": []})
        _MEM[path] = (now + RETRY_TTL, set(), "none")
        return set(), "none"

from __future__ import annotations

import json
import os
import tempfile
import time
from typing import Optional

from .data.base import DataError, http_json

EXCHANGE_INFO = "https://api.binance.com/api/v3/exchangeInfo"
UNIVERSE_TTL_SECONDS = 6 * 3600
NEW_LISTING_DAYS = 45

STABLE_BASES = {
    "USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "USDD", "USDE",
    "USDS", "USD1", "AEUR", "EURT", "XSGD", "GYEN", "BIDR", "IDRT",
}
FIAT_BASES = {
    "EUR", "GBP", "AUD", "TRY", "BRL", "ARS", "JPY", "RUB", "UAH",
    "ZAR", "NGN", "PLN", "RON", "CZK", "MXN", "COP", "BIDR",
}


def _eligible(item: dict) -> bool:
    if item.get("status") != "TRADING":
        return False
    if item.get("quoteAsset") != "USDT":
        return False
    if item.get("isSpotTradingAllowed") is False:
        return False
    base = str(item.get("baseAsset") or "").upper()
    if not base or base in STABLE_BASES or base in FIAT_BASES:
        return False
    return True


def parse_exchange_info(doc: dict, now_ms: Optional[int] = None,
                        new_days: int = NEW_LISTING_DAYS) -> dict:
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    window = new_days * 86_400_000
    symbols = []
    for item in (doc or {}).get("symbols") or []:
        if not _eligible(item):
            continue
        onboard = item.get("onboardDate")
        try:
            onboard = int(onboard) if onboard else 0
        except (TypeError, ValueError):
            onboard = 0
        fresh = bool(onboard and 0 <= now_ms - onboard <= window)
        symbols.append({
            "symbol": str(item["symbol"]).upper(),
            "base": str(item.get("baseAsset") or "").upper(),
            "new_listing": fresh,
        })
    symbols.sort(key=lambda row: row["symbol"])
    return {
        "at": now_ms // 1000,
        "source": "binance",
        "count": len(symbols),
        "new_count": sum(1 for row in symbols if row["new_listing"]),
        "symbols": symbols,
    }


def _cache_path(cache_dir: str) -> str:
    return os.path.join(cache_dir, "universe.json")


def _known_path(cache_dir: str) -> str:
    return os.path.join(cache_dir, "universe_known.json")


def _track_first_seen(cache_dir: str, doc: dict,
                      new_days: int = NEW_LISTING_DAYS) -> dict:
    """Flag coins that first appeared on the exchange after we started.

    Binance's exchangeInfo no longer carries onboardDate, so the first time we
    see a symbol is the only reliable listing signal. The very first run seeds
    the table without flagging everything as new.
    """
    path = _known_path(cache_dir)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            known = json.load(fh).get("first_seen") or {}
    except (OSError, ValueError, AttributeError):
        known = {}
    seeding = not known
    now = int(time.time())
    window = new_days * 86_400
    for row in doc.get("symbols") or []:
        symbol = row["symbol"]
        seen = known.get(symbol)
        if seen is None:
            known[symbol] = 0 if seeding else now
            row["new_listing"] = False if seeding else True
        else:
            row["new_listing"] = (not seeding and now - int(seen) <= window)
    _write_cache(path, {"at": now, "first_seen": known})
    doc["new_count"] = sum(1 for row in doc["symbols"] if row.get("new_listing"))
    return doc


def _read_cache(path: str) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        if isinstance(doc, dict) and isinstance(doc.get("symbols"), list):
            doc.setdefault("count", len(doc["symbols"]))
            doc.setdefault("new_count", sum(
                1 for row in doc["symbols"] if row.get("new_listing")))
            doc.setdefault("source", "cache")
            return doc
    except (OSError, ValueError):
        pass
    return None


def _write_cache(path: str, doc: dict) -> None:
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def load_universe(cache_dir: str, ttl: int = UNIVERSE_TTL_SECONDS,
                  offline: bool = False, refresh: bool = False,
                  timeout: int = 20,
                  new_days: int = NEW_LISTING_DAYS) -> dict:
    """All tradable USDT spot pairs, cached on disk for ``ttl`` seconds."""
    path = _cache_path(cache_dir)
    cached = _read_cache(path)
    age = int(time.time() - cached["at"]) if cached and cached.get("at") else None

    if cached and (offline or (not refresh and age is not None and age < ttl)):
        doc = dict(cached)
        doc["cached"] = True
        doc["age_seconds"] = age
        return doc

    if offline:
        if cached:
            doc = dict(cached)
            doc["cached"] = True
            doc["age_seconds"] = age
            return doc
        raise DataError("offline mode needs a universe cache at %s" % path)

    try:
        payload = http_json(EXCHANGE_INFO, timeout=timeout, retries=1)
        doc = parse_exchange_info(payload, new_days=new_days)
        doc = _track_first_seen(cache_dir, doc, new_days=new_days)
        _write_cache(path, doc)
        doc["cached"] = False
        doc["age_seconds"] = 0
        return doc
    except DataError:
        if cached:
            doc = dict(cached)
            doc["cached"] = True
            doc["age_seconds"] = age
            doc["stale"] = True
            return doc
        raise


def _normalize(symbol: str) -> str:
    clean = str(symbol).upper().replace("-", "").replace("/", "").replace("_", "")
    if clean.endswith("USD") and not clean.endswith("USDT"):
        clean += "T"
    return clean


def resolve_crypto_symbols(spec: dict, cache_dir: str,
                           offline: bool = False,
                           refresh: bool = False) -> tuple:
    """Return ``(symbols, meta, universe_doc)`` for one crypto scan spec.

    ``all_symbols`` pulls every eligible Binance USDT pair (memes and fresh
    listings included) and merges the hand-written ``symbols`` list on top, so
    the majors are always scanned even when the exchange call fails.
    """
    spec = spec or {}
    extras = []
    for raw in spec.get("symbols") or []:
        symbol = _normalize(raw)
        if symbol and symbol not in extras:
            extras.append(symbol)
    excluded = {_normalize(item) for item in spec.get("exclude") or []}

    meta = {}
    universe_doc = None
    dynamic = []
    if spec.get("all_symbols"):
        try:
            universe_doc = load_universe(
                cache_dir,
                ttl=int(spec.get("universe_ttl", UNIVERSE_TTL_SECONDS)),
                offline=offline,
                refresh=refresh,
                new_days=int(spec.get("new_listing_days", NEW_LISTING_DAYS)),
            )
            for row in universe_doc["symbols"]:
                if row["symbol"] in excluded:
                    continue
                dynamic.append(row["symbol"])
                meta[row["symbol"]] = row
        except DataError as exc:
            universe_doc = {"error": str(exc), "count": 0, "symbols": []}

    symbols = []
    for symbol in extras + dynamic:
        if symbol in excluded or symbol in symbols:
            continue
        symbols.append(symbol)

    cap = int(spec.get("max_symbols") or 0)
    if cap > 0:
        symbols = symbols[:cap]
        meta = {key: value for key, value in meta.items() if key in symbols}
    for symbol in symbols:
        meta.setdefault(symbol, {"symbol": symbol, "base": "", "new_listing": False})

    return symbols, meta, universe_doc


def new_listing_symbols(universe_doc: Optional[dict]) -> set:
    if not universe_doc:
        return set()
    return {row["symbol"] for row in universe_doc.get("symbols") or []
            if row.get("new_listing")}

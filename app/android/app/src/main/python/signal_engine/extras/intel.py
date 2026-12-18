from __future__ import annotations

import datetime as dt
import threading
import time

from ..store import list_signals
from .skills import SkillError, run_json, trader_config, workspace

_CACHE = {}
_LOCK = threading.Lock()
_DEFAULT_TTL = {"news": 180, "analyst": 6 * 3600, "pelosi": 1800}


def _cached(key: str, ttl: int, force: bool, builder):
    now = time.time()
    if not force:
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and now - hit["at"] < ttl:
                payload = dict(hit["value"])
                payload["cached"] = True
                payload["age_seconds"] = int(now - hit["at"])
                return payload
    value = builder()
    with _LOCK:
        _CACHE[key] = {"at": now, "value": value}
    result = dict(value)
    result["cached"] = False
    result["age_seconds"] = 0
    return result


def _ttl(cfg: dict, name: str) -> int:
    extras = cfg.get("extras") or {}
    return int((extras.get("ttl") or {}).get(name, _DEFAULT_TTL.get(name, 300)))


def yahoo_ticker(symbol: str, market: str = "") -> str:
    clean = str(symbol or "").upper().replace("/", "").replace("-", "")
    if market == "forex" or (len(clean) == 6 and clean.isalpha()
                             and clean not in ("AAPL", "MSFT")):
        return clean[:3] + clean[3:] + "=X" if market == "forex" else clean
    if clean.endswith("USDT"):
        return clean[:-4] + "-USD"
    if clean.endswith("USD") and market == "crypto":
        return clean[:-3] + "-USD"
    return clean


def default_tickers(cfg: dict, limit: int = 12) -> list:
    """Tickers from the newest active signals, deduped across markets."""
    rows = list_signals(cfg["db_path"], limit=120, status="active")
    tickers, seen = [], set()
    for row in rows:
        ticker = yahoo_ticker(row["symbol"], row["market"])
        if ticker and ticker not in seen:
            seen.add(ticker)
            tickers.append(ticker)
        if len(tickers) >= limit:
            break
    fallback = ((cfg.get("extras") or {}).get("news_tickers") or [])
    for ticker in fallback:
        if ticker.upper() not in seen:
            seen.add(ticker.upper())
            tickers.append(ticker.upper())
    return tickers[:limit]


def news(cfg: dict, tickers=None, hours: int = 48, include_seen: bool = False,
         force: bool = False) -> dict:
    wanted = [str(item).strip().upper() for item in (tickers or []) if item]
    if not wanted:
        wanted = default_tickers(cfg)
    if not wanted:
        raise SkillError("koi ticker nahi mila. Symbol bhejein, e.g. BTC-USD, AAPL")
    hours = max(1, min(int(hours or 48), 24 * 14))
    include_seen = bool(include_seen)
    key = "news:%s:%s:%s" % (",".join(sorted(wanted)), hours, include_seen)

    def build():
        folder = workspace(cfg)
        config = trader_config(cfg)
        args = [
            "--tickers", *wanted,
            "--config", config,
            "--state", "%s/state/news.json" % folder,
            "--portfolio", "%s/portfolio.json" % folder,
            "--watchlist", "%s/watchlist.json" % folder,
            "--plan", "%s/plan.json" % folder,
            "--hours", hours,
            "--json", "--dry-run",
        ]
        if include_seen:
            args.append("--all")
        payload, _code, stderr = run_json(
            "trader-news", "news.py", args, cwd=folder, timeout=120)
        items = payload.get("items") or []
        return {
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "tickers": wanted,
            "items": items[:200],
            "count": len(items),
            "new": sum(1 for item in items if item.get("new")),
            "moves": payload.get("moves") or [],
            "notes": payload.get("notes") or [],
            "skill_note": stderr[:300] if stderr else "",
        }

    return _cached(key, _ttl(cfg, "news"), force, build)


def analyst(cfg: dict, tickers, quarters: int = 6, force: bool = False) -> dict:
    wanted = []
    for item in tickers or []:
        clean = str(item).strip().upper()
        if clean.endswith("-USD") or clean.endswith("=X"):
            continue
        if clean.isalpha() and 1 <= len(clean) <= 6 and clean not in wanted:
            wanted.append(clean)
    if not wanted:
        fallback = ((cfg.get("extras") or {}).get("analyst_tickers") or [])
        wanted = [str(item).strip().upper() for item in fallback
                  if str(item).strip().isalpha()]
    if not wanted:
        raise SkillError("SEC facts sirf US stocks ke liye hain (e.g. AAPL, NVDA)")
    quarters = max(1, min(int(quarters or 6), 12))
    key = "analyst:%s:%s" % (",".join(sorted(wanted)), quarters)

    def build():
        folder = workspace(cfg)
        config = trader_config(cfg)
        payload, _code, stderr = run_json(
            "trader-analyst", "facts.py",
            [*wanted, "--config", config, "--quarters", quarters, "--json"],
            cwd=folder, timeout=150,
        )
        rows = []
        for entry in payload if isinstance(payload, list) else []:
            result = entry.get("result") or {}
            rows.append({
                "ticker": entry.get("ticker"),
                "name": result.get("name") or entry.get("ticker"),
                "changes": entry.get("changes") or [],
                "note": entry.get("note") or "",
                "filings": entry.get("filings"),
            })
        return {
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "tickers": wanted,
            "quarters": quarters,
            "companies": rows,
            "count": len(rows),
            "skill_note": stderr[:300] if stderr else "",
        }

    return _cached(key, _ttl(cfg, "analyst"), force, build)


def pelosi(cfg: dict, year: int = None, limit: int = 40,
           force: bool = False) -> dict:
    year = int(year or dt.date.today().year)
    limit = max(1, min(int(limit or 40), 200))
    key = "pelosi:%s:%s" % (year, limit)

    def build():
        folder = workspace(cfg)
        payload, _code, stderr = run_json(
            "trader-pelosi", "ptr.py",
            ["index", "--year", year, "--limit", limit, "--json"],
            cwd=folder, timeout=120,
        )
        rows = payload if isinstance(payload, list) else []
        return {
            "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "year": year,
            "filings": rows[:limit],
            "count": len(rows),
            "skill_note": stderr[:300] if stderr else "",
        }

    return _cached(key, _ttl(cfg, "pelosi"), force, build)

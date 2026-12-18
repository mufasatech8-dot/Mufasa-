from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc


def to_et(ts_ms: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts_ms / 1000, tz=UTC).astimezone(ET)


def to_utc(ts_ms: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts_ms / 1000, tz=UTC)


def market_open(market: str, ts_ms: int) -> bool:
    """Whether the market is open at this instant.

    crypto: always. forex: Sun 21:00 UTC to Fri 21:00 UTC. stocks: NYSE
    09:30-16:00 New York, weekdays (exchange holidays are not modelled).
    """
    if market == "crypto":
        return True
    if market == "forex":
        utc = to_utc(ts_ms)
        weekday = utc.weekday()  # Monday is 0
        if weekday == 5:
            return False
        if weekday == 6:
            return utc.hour >= 21
        if weekday == 4:
            return utc.hour < 21
        return True
    if market == "stocks":
        et = to_et(ts_ms)
        if et.weekday() >= 5:
            return False
        minutes = et.hour * 60 + et.minute
        return 570 <= minutes < 960
    raise ValueError("unknown market: %s" % market)


def session_key(market: str, ts_ms: int) -> str:
    """A key that groups intraday candles of the same trading session."""
    if market == "stocks":
        return to_et(ts_ms).date().isoformat()
    return to_utc(ts_ms).date().isoformat()


def session_minutes(market: str, ts_ms: int) -> int:
    """Minutes since the session date started, used by range strategies."""
    if market == "stocks":
        et = to_et(ts_ms)
        return et.hour * 60 + et.minute
    utc = to_utc(ts_ms)
    return utc.hour * 60 + utc.minute

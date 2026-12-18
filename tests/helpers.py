from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from signal_engine.models import INTERVAL_MS, Candle


def make_series(prices, start_ts=1762344000000, interval="15m",
                spread=0.5, volume=1000.0):
    step = INTERVAL_MS[interval]
    candles = []
    for index, price in enumerate(prices):
        previous = prices[index - 1] if index else price
        candles.append(Candle(
            ts=start_ts + index * step,
            open=previous,
            high=max(previous, price) + spread,
            low=min(previous, price) - spread,
            close=price,
            volume=volume,
        ))
    return candles


def utc_ms(year, month, day, hour=0, minute=0):
    return int(dt.datetime(year, month, day, hour, minute,
                           tzinfo=dt.timezone.utc).timestamp() * 1000)


def et_ms(year, month, day, hour=0, minute=0):
    return int(dt.datetime(year, month, day, hour, minute,
                           tzinfo=ZoneInfo("America/New_York")).timestamp() * 1000)

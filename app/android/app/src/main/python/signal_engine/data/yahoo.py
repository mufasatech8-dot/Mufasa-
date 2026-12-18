from __future__ import annotations

import math
import urllib.parse

from ..models import INTERVAL_MS, Candle
from .base import DataError, http_json

BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
INTERVALS = {"1m", "5m", "15m", "30m", "1h", "1d"}


class YahooAdapter:
    name = "yahoo"

    def __init__(self, market: str):
        self.market = market

    def normalize(self, symbol: str) -> str:
        clean = symbol.strip().upper().replace("/", "").replace(" ", "")
        if self.market == "forex":
            if "=" not in clean:
                clean += "=X"
            return clean
        return clean.replace(".", "-")

    @staticmethod
    def _range_for(timeframe: str, limit: int) -> str:
        if timeframe == "1d":
            days = limit
            if days <= 30:
                return "1mo"
            if days <= 90:
                return "3mo"
            if days <= 180:
                return "6mo"
            if days <= 365:
                return "1y"
            if days <= 730:
                return "2y"
            if days <= 1825:
                return "5y"
            return "10y"
        minutes = INTERVAL_MS.get(timeframe, 900_000) // 60_000
        days = int(math.ceil(limit * minutes / 60.0 / 24.0)) + 2
        if days <= 1:
            return "1d"
        if days <= 5:
            return "5d"
        if days <= 30:
            return "1mo"
        if days <= 90:
            return "3mo"
        if days <= 180:
            return "6mo"
        return "1y"

    def fetch(self, symbol: str, timeframe: str, limit: int = 500) -> list:
        if timeframe not in INTERVALS:
            raise DataError("yahoo does not support timeframe %s" % timeframe)
        params = {
            "interval": timeframe,
            "range": self._range_for(timeframe, limit),
            "includePrePost": "false",
            "events": "div,splits",
        }
        url = BASE_URL + urllib.parse.quote(symbol, safe="") + "?" + urllib.parse.urlencode(params)
        data = http_json(url)

        chart = (data or {}).get("chart") or {}
        result = chart.get("result") or []
        if not result:
            err = (chart.get("error") or {}).get("description") or "no result"
            raise DataError("yahoo: %s" % err)

        item = result[0]
        timestamps = item.get("timestamp") or []
        quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []

        candles = []
        for idx, ts in enumerate(timestamps):
            try:
                values = (opens[idx], highs[idx], lows[idx], closes[idx])
            except IndexError:
                continue
            if any(v is None for v in values):
                continue
            volume = volumes[idx] if idx < len(volumes) and volumes[idx] is not None else 0
            candles.append(
                Candle(
                    ts=int(ts) * 1000,
                    open=float(values[0]),
                    high=float(values[1]),
                    low=float(values[2]),
                    close=float(values[3]),
                    volume=float(volume),
                )
            )

        if not candles:
            raise DataError("yahoo returned no usable candles for %s" % symbol)
        return candles[-limit:]

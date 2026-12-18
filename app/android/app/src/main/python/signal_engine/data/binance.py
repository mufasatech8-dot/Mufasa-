from __future__ import annotations

import urllib.parse

from ..models import Candle
from .base import DataError, http_json

BASE_URL = "https://api.binance.com/api/v3/klines"
FUTURES_URL = "https://fapi.binance.com/fapi/v1/klines"
INTERVALS = {"1m", "5m", "15m", "30m", "1h", "1d"}


class BinanceAdapter:
    name = "binance"

    @staticmethod
    def normalize(symbol: str) -> str:
        clean = symbol.upper().replace("-", "").replace("/", "").replace("_", "")
        if clean.endswith("USD") and not clean.endswith("USDT"):
            clean += "T"
        return clean

    def fetch(self, symbol: str, timeframe: str, limit: int = 500) -> list:
        # Futures-only alts (RIVERUSDT etc.) are not listed on spot, so the
        # spot call fails and the perp klines are used instead.
        try:
            return self._fetch(BASE_URL, symbol, timeframe, limit)
        except DataError:
            return self._fetch(FUTURES_URL, symbol, timeframe, limit)

    def _fetch(self, base_url: str, symbol: str, timeframe: str,
               limit: int = 500) -> list:
        if timeframe not in INTERVALS:
            raise DataError("binance does not support timeframe %s" % timeframe)

        remaining = max(1, limit)
        end_time = None
        candles: list = []

        while remaining > 0:
            batch_size = min(1000, remaining)
            params = {"symbol": symbol, "interval": timeframe, "limit": batch_size}
            if end_time is not None:
                params["endTime"] = end_time
            url = base_url + "?" + urllib.parse.urlencode(params)
            rows = http_json(url)
            if not isinstance(rows, list) or not rows:
                break
            batch = [
                Candle(
                    ts=int(row[0]),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
                for row in rows
            ]
            candles = batch + candles
            remaining -= len(batch)
            if len(batch) < batch_size:
                break
            end_time = batch[0].ts - 1

        candles.sort(key=lambda c: c.ts)
        if not candles:
            raise DataError("binance returned no candles for %s %s" % (symbol, timeframe))
        return candles[-limit:]

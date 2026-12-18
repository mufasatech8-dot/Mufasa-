from __future__ import annotations

from typing import Optional

from ..models import SignalDraft


class CandleStrategy:
    name = "base"
    defaults: dict = {}

    def __init__(self, params: Optional[dict] = None):
        self.params = dict(self.defaults)
        if params:
            self.params.update(params)
        self._cache_key = None
        self._cache: dict = {}

    def warmup(self) -> int:
        return 0

    def compute(self, candles) -> dict:
        return {}

    def context(self, candles) -> dict:
        # Keyed by content, not id(): a multi-symbol scan rebinds one list
        # variable, so CPython can reuse the same id for the next symbol and
        # hand it the previous symbol's indicators.
        key = (len(candles),
               candles[0].ts if candles else None,
               candles[-1].ts if candles else None,
               hash(tuple((c.ts, c.high, c.low, c.close) for c in candles)))
        if self._cache_key != key:
            self._cache = self.compute(candles)
            self._cache_key = key
        return self._cache

    def evaluate(self, candles, index: int) -> Optional[SignalDraft]:
        raise NotImplementedError

    def describe(self) -> str:
        return self.name

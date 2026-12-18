from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Optional

INTERVAL_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "1d": 86_400_000,
}

MARKETS = ("stocks", "crypto", "forex")


@dataclass(frozen=True)
class Candle:
    ts: int  # open time, epoch milliseconds UTC
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def close_time(self, timeframe: str) -> int:
        return self.ts + INTERVAL_MS.get(timeframe, 60_000)


@dataclass
class SignalDraft:
    entry: float
    sl: float
    tp1: float
    tp2: float
    confidence: float
    note: str = ""
    session_key: Optional[str] = None
    side: str = "long"

    @property
    def risk(self) -> float:
        if self.side == "short":
            return self.sl - self.entry
        return self.entry - self.sl

    @property
    def rr(self) -> float:
        if self.risk <= 0:
            return 0.0
        if self.side == "short":
            return (self.entry - self.tp1) / self.risk
        return (self.tp1 - self.entry) / self.risk

    def valid(self) -> bool:
        if self.side == "short":
            return (
                self.entry > 0
                and self.sl > self.entry
                and 0 < self.tp1 < self.entry
                and 0 < self.tp2 <= self.tp1
                and self.risk > 0
            )
        if self.side != "long":
            return False
        return (
            self.entry > 0
            and self.sl > 0
            and self.sl < self.entry
            and self.tp1 > self.entry
            and self.tp2 >= self.tp1
            and self.risk > 0
        )


@dataclass
class Signal:
    symbol: str
    market: str
    timeframe: str
    strategy: str
    entry: float
    sl: float
    tp1: float
    tp2: float
    confidence: float
    created_at: str
    note: str = ""
    status: str = "active"
    side: str = "long"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def rr(self) -> float:
        if self.side == "short":
            risk = self.sl - self.entry
            if risk <= 0:
                return 0.0
            return (self.entry - self.tp1) / risk
        risk = self.entry - self.sl
        if risk <= 0:
            return 0.0
        return (self.tp1 - self.entry) / risk

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "market": self.market,
            "timeframe": self.timeframe,
            "strategy": self.strategy,
            "side": self.side,
            "entry": round(self.entry, 8),
            "sl": round(self.sl, 8),
            "tp1": round(self.tp1, 8),
            "tp2": round(self.tp2, 8),
            "rr": round(self.rr, 2),
            "confidence": round(self.confidence, 1),
            "status": self.status,
            "created_at": self.created_at,
            "note": self.note,
            "tags": [],
        }

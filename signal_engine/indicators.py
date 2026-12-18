from __future__ import annotations

from typing import List, Optional


def ema(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    multiplier = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    previous = seed
    for idx in range(period, len(values)):
        previous = values[idx] * multiplier + previous * (1 - multiplier)
        out[idx] = previous
    return out


def rsi(values: List[float], period: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    if period <= 0 or len(values) <= period:
        return out

    gains = 0.0
    losses = 0.0
    for idx in range(1, period + 1):
        change = values[idx] - values[idx - 1]
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1 + avg_gain / avg_loss)

    for idx in range(period + 1, len(values)):
        change = values[idx] - values[idx - 1]
        avg_gain = (avg_gain * (period - 1) + max(change, 0.0)) / period
        avg_loss = (avg_loss * (period - 1) + max(-change, 0.0)) / period
        out[idx] = 100.0 if avg_loss == 0 else 100.0 - 100.0 / (1 + avg_gain / avg_loss)
    return out


def atr(candles, period: int = 14) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(candles)
    if period <= 0 or len(candles) <= period:
        return out

    true_ranges = []
    for idx in range(1, len(candles)):
        current = candles[idx]
        previous = candles[idx - 1]
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - previous.close),
                abs(current.low - previous.close),
            )
        )

    previous_atr = sum(true_ranges[:period]) / period
    out[period] = previous_atr
    for idx in range(period + 1, len(candles)):
        previous_atr = (previous_atr * (period - 1) + true_ranges[idx - 1]) / period
        out[idx] = previous_atr
    return out


def highest(values: List[float], start: int, end: int) -> Optional[float]:
    window = values[start:end]
    return max(window) if window else None


def lowest(values: List[float], start: int, end: int) -> Optional[float]:
    window = values[start:end]
    return min(window) if window else None


def average(values: List[float]) -> float:
    return sum(values) / len(values) if values else 0.0

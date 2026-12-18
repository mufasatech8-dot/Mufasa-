from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .sessions import market_open, session_key


@dataclass
class Trade:
    entry_index: int
    exit_index: int
    entry_ts: int
    exit_ts: int
    entry: float
    sl: float
    take: float
    exit_price: float
    outcome: str  # target | stop | expired
    r: float
    confidence: float = 0.0
    side: str = "long"


@dataclass
class BacktestResult:
    market: str
    symbol: str
    timeframe: str
    strategy: str
    trades: list = field(default_factory=list)
    source: str = ""
    params: dict = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.trades)

    @property
    def wins(self) -> int:
        return sum(1 for t in self.trades if t.r > 0)

    @property
    def losses(self) -> int:
        return sum(1 for t in self.trades if t.r < 0)

    @property
    def win_rate(self) -> float:
        return self.wins / self.count if self.count else 0.0

    @property
    def avg_r(self) -> float:
        return sum(t.r for t in self.trades) / self.count if self.count else 0.0

    @property
    def profit_factor(self) -> float:
        gross_win = sum(t.r for t in self.trades if t.r > 0)
        gross_loss = abs(sum(t.r for t in self.trades if t.r < 0))
        if gross_loss == 0:
            return float("inf") if gross_win > 0 else 0.0
        return gross_win / gross_loss

    def max_drawdown(self) -> float:
        equity = 0.0
        peak = 0.0
        worst = 0.0
        for trade in self.trades:
            equity += trade.r
            peak = max(peak, equity)
            worst = min(worst, equity - peak)
        return worst

    def to_dict(self) -> dict:
        outcomes = {}
        for trade in self.trades:
            outcomes[trade.outcome] = outcomes.get(trade.outcome, 0) + 1
        return {
            "market": self.market,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "strategy": self.strategy,
            "source": self.source,
            "trades": self.count,
            "wins": self.wins,
            "losses": self.losses,
            "win_rate": round(self.win_rate * 100, 1),
            "avg_r": round(self.avg_r, 3),
            "profit_factor": round(self.profit_factor, 2)
            if self.profit_factor != float("inf") else "inf",
            "max_drawdown_r": round(self.max_drawdown(), 2),
            "outcomes": outcomes,
            "params": self.params,
        }

    def summary(self) -> str:
        if not self.trades:
            return "%s %s %s: no trades (strategy fired nothing)" % (
                self.symbol, self.timeframe, self.strategy)
        lines = [
            "%s %s %s: %d trades, win rate %.1f%%, avg R %.2f, "
            "profit factor %.2f, max drawdown %.2fR"
            % (self.symbol, self.timeframe, self.strategy, self.count,
               self.win_rate * 100, self.avg_r, self.profit_factor,
               self.max_drawdown()),
        ]
        outcomes = {}
        for trade in self.trades:
            outcomes[trade.outcome] = outcomes.get(trade.outcome, 0) + 1
        lines.append("  outcomes: " + ", ".join(
            "%s %d" % (name, count) for name, count in sorted(outcomes.items())))
        return "\n".join(lines)


def simulate_trade(candles, index: int, draft, target: str = "tp1",
                   max_hold: int = 48, fee_bps: float = 0.0) -> Optional[Trade]:
    """Walk bars after the entry. A bar that touches both stop and target is
    counted as a stop (worst case). Shorts measure R from entry down to the
    target, so a stop is still -1R and the fee drag is identical."""
    short = getattr(draft, "side", "long") == "short"
    risk = (draft.sl - draft.entry) if short else (draft.entry - draft.sl)
    if risk <= 0:
        return None
    take = draft.tp1 if target == "tp1" else draft.tp2
    if short:
        if take >= draft.entry:
            return None
    elif take <= draft.entry:
        return None

    fee_r = (fee_bps / 10_000.0) * 2.0 * (draft.entry / risk) if fee_bps else 0.0
    last_index = min(len(candles) - 1, index + max_hold)

    for cursor in range(index + 1, last_index + 1):
        candle = candles[cursor]
        stop_hit = candle.high >= draft.sl if short else candle.low <= draft.sl
        if stop_hit:
            return Trade(
                entry_index=index, exit_index=cursor,
                entry_ts=candles[index].ts, exit_ts=candle.ts,
                entry=draft.entry, sl=draft.sl, take=take,
                exit_price=draft.sl, outcome="stop", r=-1.0 - fee_r,
                confidence=draft.confidence,
                side="short" if short else "long",
            )
        take_hit = candle.low <= take if short else candle.high >= take
        if take_hit:
            r = ((draft.entry - take) if short else (take - draft.entry)) / risk
            return Trade(
                entry_index=index, exit_index=cursor,
                entry_ts=candles[index].ts, exit_ts=candle.ts,
                entry=draft.entry, sl=draft.sl, take=take,
                exit_price=take, outcome="target", r=r - fee_r,
                confidence=draft.confidence,
                side="short" if short else "long",
            )

    candle = candles[last_index]
    r = ((draft.entry - candle.close) if short else (candle.close - draft.entry)) / risk
    return Trade(
        entry_index=index, exit_index=last_index,
        entry_ts=candles[index].ts, exit_ts=candle.ts,
        entry=draft.entry, sl=draft.sl, take=take,
        exit_price=candle.close, outcome="expired", r=r - fee_r,
        confidence=draft.confidence,
        side="short" if short else "long",
    )


def run_backtest(candles, strategy, market: str, symbol: str,
                 timeframe: str, min_confidence: float = 0.0,
                 target: str = "tp1", max_hold: int = 48,
                 fee_bps: float = 0.0, one_per_session: bool = True,
                 source: str = "") -> BacktestResult:
    result = BacktestResult(
        market=market, symbol=symbol, timeframe=timeframe,
        strategy=strategy.name, source=source, params=dict(strategy.params),
    )
    if len(candles) < 3:
        return result

    last_exit = -1
    traded_sessions = set()
    start = max(strategy.warmup(), 1)

    for index in range(start, len(candles) - 1):
        if index <= last_exit:
            continue
        if not market_open(market, candles[index].ts):
            continue
        draft = strategy.evaluate(candles, index)
        if not draft or not draft.valid():
            continue
        if draft.confidence < min_confidence:
            continue
        key = draft.session_key or session_key(market, candles[index].ts)
        if one_per_session and key in traded_sessions:
            continue
        trade = simulate_trade(candles, index, draft, target=target,
                               max_hold=max_hold, fee_bps=fee_bps)
        if not trade:
            continue
        result.trades.append(trade)
        last_exit = trade.exit_index
        traded_sessions.add(key)

    return result

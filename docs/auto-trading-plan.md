# Mufasa Auto Trading — Design & Implementation Plan

Status: **Phase 1 (auto paper demo) implemented in app v1.5.3** (2026-11-09). Phases 2–3 deliberately not built; live gates stay off.
Scope: paper → Binance testnet → Binance live (spot, long-only). DEX chains (Solana/Base) and futures/leverage/shorts are explicitly out of scope for v1.

---

## 1. Concept

Auto trading means the bot itself takes every approved signal from scan to exit:

```
scan → filters → size → entry order → SL/TP bracket → monitor → exit → log
```

The user arms auto mode once (per session). Every trade is then placed without typing `LIVE` again, but every trade is still logged with a reason. Arming expires automatically.

This reuses what already exists:

| Existing piece | File | Reused for |
| --- | --- | --- |
| Signal scan + dedupe | `signal_engine/engine.py`, `signal_engine/jobs.py`, `signal_engine/runner.py` | source of `active` signals |
| Risk-first sizing | `signal_engine/extras/sizing.py` `size_signal()` | order size |
| Paper book + PnL | `signal_engine/extras/paper.py` | paper mode, reset/restore unchanged |
| Order + gates | `signal_engine/extras/trading.py` `order()`, `settle()` | mode gates, paper orders |
| Binance adapter | `signal_engine/extras/binance.py` | testnet/live orders |
| API + UI | `signal_engine/api.py`, `app/www/*` | routes, Trades tab |

New module: `signal_engine/extras/auto.py` (executor + monitor + risk rails).

---

## 2. Prerequisites (all must be true before live)

1. **Binance key currently fails** with `401 -2015 (Invalid API-key, IP, or permissions)`. The key worked before the LAN subnet changed (`192.168.110.x` → `192.168.0.x`), so the most likely cause is the **public IP whitelist**. Fix in Binance → API Management:
   - update the IP whitelist to the current public IP (or remove the restriction only temporarily), and
   - confirm **Enable Spot & Margin Trading** is ON, **Enable Withdrawals** is OFF.
2. **Spot USDT balance** — last check showed 0 free USDT (only Earn `LD*` tokens). Live needs spendable USDT.
3. **Expectancy gate** — current backtest expectancy is negative and signals are 0–1 per cycle. Auto-live on a negative edge loses money faster, not slower. Phases 1–2 exist to measure this before risking cash.

Until 1–3 are satisfied, `mode: "binance-live"` must stay blocked.

---

## 3. Modes and gates

| Mode | Real money | Requirement |
| --- | --- | --- |
| `paper` | no | default; no keys needed |
| `binance-testnet` | no (fake funds) | `BINANCE_TESTNET_API_KEY` / `..._SECRET` |
| `binance-live` | **yes** | `trading.auto.mode = "binance-live"` **and** `trading.allow_live = true` **and** env `ALLOW_LIVE_TRADING=1` **and** Binance keys **and** typed arming phrase |

Existing triple gate stays. Auto adds a fourth, time-boxed layer: an **arming session** (`armed_until`). When it expires, the executor stops opening new trades. Open positions keep their exchange-side SL/TP bracket and are still reconciled.

Arming phrases (typed exactly):

- paper → `ARM PAPER`
- testnet → `ARM TESTNET`
- live → `ARM LIVE`

Disarm → `DISARM`, flatten → `FLATTEN`.

Arming is per mode; switching mode requires re-arming with the new phrase. Live arming also re-checks env + keys at arm time and every poll.

---

## 4. Config

Add to `signal_engine/config.py` → `DEFAULTS.trading.auto`:

```json
"auto": {
  "enabled": false,
  "mode": "paper",
  "arm_minutes": 480,
  "max_arm_minutes": 1440,
  "poll_seconds": 15,
  "markets": ["crypto"],
  "symbols": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
  "min_confidence": 70.0,
  "max_signal_age_minutes": 10,
  "risk_per_trade_usd": 5.0,
  "max_order_usd": 50.0,
  "max_open_positions": 2,
  "max_trades_per_day": 10,
  "daily_loss_limit_usd": 20.0,
  "max_consecutive_losses": 2,
  "cooldown_minutes": 240,
  "fee_bps": 10,
  "slippage_bps": 8,
  "flatten_on_daily_loss": true
}
```

Notes:

- `fee_bps` / `slippage_bps` apply to paper and testnet PnL so stats are comparable to live (current `trading.fee_bps` is 0).
- Overrides stay server-side. The APK never holds keys or auto limits.
- `enabled: false` is the hard off switch; the executor does nothing if false even when armed.

---

## 5. Data model — new `data/auto.db`

Do **not** store the auto ledger in `data/paper.db`: Reset/Restore wipes paper tables, and live history must survive that.

```sql
CREATE TABLE IF NOT EXISTS auto_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  mode TEXT NOT NULL DEFAULT 'paper',
  armed_until INTEGER NOT NULL DEFAULT 0,
  armed_at TEXT,
  armed_by TEXT,
  day TEXT NOT NULL DEFAULT '',          -- UTC YYYY-MM-DD
  day_pnl REAL NOT NULL DEFAULT 0,
  day_trades INTEGER NOT NULL DEFAULT 0,
  consecutive_losses INTEGER NOT NULL DEFAULT 0,
  paused_until INTEGER NOT NULL DEFAULT 0,
  last_poll_at INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT
);

CREATE TABLE IF NOT EXISTS auto_orders (
  id TEXT PRIMARY KEY,
  signal_id TEXT NOT NULL UNIQUE,        -- idempotency: one trade per signal
  mode TEXT NOT NULL,
  symbol TEXT NOT NULL,
  qty REAL NOT NULL,
  entry REAL NOT NULL,
  sl REAL NOT NULL,
  tp REAL NOT NULL,
  client_order_id TEXT UNIQUE,           -- mfs-<signal_id>
  entry_order_id TEXT,
  oco_id TEXT,
  status TEXT NOT NULL,                  -- pending|open|closed|canceled|error
  opened_at TEXT,
  closed_at TEXT,
  exit_price REAL,
  pnl REAL,
  fee REAL,
  note TEXT
);

CREATE TABLE IF NOT EXISTS auto_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  level TEXT NOT NULL,                   -- info|warn|error
  stage TEXT NOT NULL,                   -- scan|filter|size|entry|bracket|monitor|exit|risk|arm
  action TEXT NOT NULL,                  -- SKIP|ENTER|EXIT|DISARM|PAUSE|ERROR|RECONCILE
  symbol TEXT,
  signal_id TEXT,
  reason TEXT,
  payload TEXT
);
```

`auto_orders.signal_id UNIQUE` is the duplicate-trade guard even if bot and API scan at the same time (today both processes scan).

---

## 6. Executor lifecycle

Run the executor in the **serve** process (daemon thread started by `serve`), not in `bot`:

- It polls the `signals` table every `poll_seconds` for `status = 'active'` rows newer than `max_signal_age_minutes` that have no `auto_orders` row.
- It also runs the monitor step (open positions, exchange reconciliation) in the same loop.
- `bot` keeps scanning only. This keeps a single writer; the DB unique constraint is the backstop.

Per candidate:

1. **Filters** (every skip writes `auto_events` with a reason):
   - `enabled` and `armed_until > now`
   - market in `markets`, symbol in `symbols`
   - `confidence >= min_confidence`
   - signal age `<= max_signal_age_minutes`
   - open positions `< max_open_positions`
   - `day_trades < max_trades_per_day`
   - not paused (`paused_until <= now`)
   - live mode: gates still valid (env + config + keys)
2. **Size** with `size_signal()`; clamp to `max_order_usd`; reject below Binance `minNotional` / `stepSize` / `tickSize`.
3. **Insert** `auto_orders` row with `status = 'pending'` (fails safely on duplicate signal).
4. **Entry**:
   - paper: `paper.place(..., side="buy")` at entry ± `slippage_bps`; fee from `auto.fee_bps`.
   - testnet/live: `POST /api/v3/order` MARKET (or LIMIT at entry) with `newClientOrderId = mfs-<signal_id>`.
5. **Bracket** (live/testnet only): `POST /api/v3/order/oco` — SELL limit at `tp`, SELL stop-limit at `sl` (stop price slightly below sl, limit price with slippage buffer). Store `oco_id`.
6. **Open** → `status = 'open'`, event `ENTER` with size + reason.
7. **Monitor** every poll:
   - paper: mark price via `trading.live_price()`; close at sl / tp1 / tp2 using the same rules as `trading.settle()`; apply fee + slippage.
   - testnet/live: list open orders; detect OCO fill via `GET /api/v3/order` and `/api/v3/myTrades`; on TP/SL fill mark closed, compute PnL from fills minus fees; cancel the leftover leg (OCO cancels it automatically, verify once).
   - Partial entry fill: bracket quantity = filled qty only.
8. **Exit** → `status = 'closed'`, event `EXIT` with price, pnl, reason (tp1/tp2/sl/manual/flatten).
9. **Risk update**: add realized pnl to `day_pnl`, increment/reset `consecutive_losses`; evaluate rails (section 7).

Reconciliation on restart:

- For every `status = 'open'` row, query the exchange. If the OCO is gone, resolve whether TP/SL filled and close the row; if orders are unknown, mark `error`, log `RECONCILE`, and **disarm**. Never place a second bracket for an existing position.

---

## 7. Risk rails

| Rail | Default | Behaviour |
| --- | --- | --- |
| risk per trade | $5 | from `size_signal` |
| max order | $50 | clamp |
| max open positions | 2 | skip new |
| max trades/day | 10 | skip + event |
| daily loss limit | $20 | disarm + optional flatten |
| consecutive losses | 2 | pause 240 min |
| signal age | 10 min | skip |
| min confidence | 70 | skip |
| market/symbol whitelist | crypto, BTC/ETH/SOL | skip |
| cash buffer | existing 10% | via `size_signal` |
| kill switch | manual | disarm + market-sell all open positions |

Kill switch must complete in under ~5 seconds and retry a failed sell 3 times before raising an `error` event and disabling auto.

Daily counters reset at UTC midnight (`auto_state.day`).

---

## 8. API routes

All go through the existing `_guard()` (API key when set).

| Method | Path | Body | Returns |
| --- | --- | --- | --- |
| GET | `/trade/auto` | – | mode, enabled, armed/armed_until, day_pnl/trades, consecutive_losses, paused_until, open positions, limits, last 20 events |
| GET | `/trade/auto/events?limit=100` | – | event tail |
| POST | `/trade/auto/arm` | `{minutes, confirm}` | armed_until |
| POST | `/trade/auto/disarm` | `{confirm:"DISARM"}` | state |
| POST | `/trade/auto/flatten` | `{confirm:"FLATTEN"}` | closed orders |

Validation rules:

- `minutes` clamped to `[5, max_arm_minutes]`.
- live arm fails with a clear error if env/config/keys are missing; never silently falls back to paper.
- testnet arm fails if testnet keys are missing.
- flatten works even when disarmed (it is an exit-only action).

---

## 9. UI plan (`app/www`)

Trades tab, new AUTO card above the equity hero:

- Mode chip: `OFF / PAPER / TESTNET / LIVE`, armed countdown, today PnL, `open/ max`, pause state.
- Buttons: **Arm**, **Disarm**, **Flatten**.
- Arm sheet: mode selector (live disabled unless `/trade/auto` says the gates are ready), duration, typed phrase field, disabled submit until the phrase matches.
- Event log list (last 50): stage chip + action + symbol + reason, red for error, amber for skip/pause — the "log first" feel from the video, but with real data.
- Signal cards show an `AUTO` badge when the signal was auto-entered.

Settings tab, read-only "Auto limits" summary (values come from server config; editing stays server-side in v1 so the phone cannot loosen risk limits).

Version note: any UI change means a version bump, service-worker cache bump, and a new APK (per the existing release checklist).

---

## 10. Exchange adapter additions (`signal_engine/extras/binance.py`)

- `exchange_info()` cached: `stepSize`, `tickSize`, `minNotional` per symbol; rounding helpers used before every order.
- `submit_bracket(symbol, qty, tp, sl)` → OCO id.
- `open_orders(symbol)` / `order(symbol, order_id)` / `my_trades(symbol)`.
- `cancel(order_id)`.
- All calls retry with backoff on 5xx/timeouts; any auth error (`-2015`, `-1022`) raises `LiveLocked` and auto-disarms.

---

## 11. Fees, slippage, and honest stats

- Paper and testnet: entry/exit adjusted by `slippage_bps`, fee subtracted using `auto.fee_bps` (default 10 bps ≈ Binance spot taker).
- Trades tab stats must show gross and net PnL separately.
- Any backtest comparison must use the same fee/slippage model, otherwise auto-paper will look better than reality.

---

## 12. Phases and acceptance criteria

### Phase 1 — Auto paper (build first)

- Executor + filters + sizing + paper orders + SL/TP monitoring + events + UI + tests.
- **Shipped in v1.5.3 (code 10):** `signal_engine/extras/auto.py`, separate `data/auto.db` ledger, executor thread in `serve`, `GET /trade/auto`, `POST /trade/auto/arm|disarm|flatten`, Trades-tab panel, `tests/test_auto.py` (14 tests).
- Defaults: crypto only, min confidence 55, max signal age 15m, $5 risk / $50 max order, 3 open, 8 trades/day, $25 daily loss, 2-loss cooldown 120m, 10 bps fee + 8 bps slippage, arm window 8h (UI arms 24h), typed `ARM PAPER`.
- **Acceptance:** 2 weeks or 100 trades; 0 duplicate orders; risk rails proven by unit tests; kill switch < 2s; net-of-fee expectancy reported; no unhandled exceptions in the log.

### Phase 2 — Binance testnet

- Same code, `mode: "binance-testnet"`, real API shapes.
- **Acceptance:** 1 week; OCO verified on exchange; forced restart reconciles with 0 orphan orders; auth/network failures disarm automatically.

### Phase 3 — Live, tiny

- Dedicated Binance **sub-account**, ~$100, trade-only key, withdrawals OFF, IP whitelist.
- Tighter caps: `risk_per_trade_usd: 2`, `max_order_usd: 25`, `max_open_positions: 1`, `daily_loss_limit_usd: 5`, `max_trades_per_day: 5`.
- **Go/no-go:** Phase 1/2 net expectancy positive over the sample; otherwise stay on paper.

---

## 13. Tests

- Unit (temp `auto.db`, fake exchange):
  - every filter and its skip event
  - duplicate signal → single order
  - max positions / max trades per day
  - daily loss → disarm (+ flatten flag)
  - consecutive losses → pause
  - arm expiry, wrong phrase, live gate failures
  - fee + slippage math
  - flatten path with a failing sell (retries, then error)
- Integration: fake exchange adapter implementing the same interface as `binance.py`; replay a day of signals.
- Manual: testnet, then sub-account live.

---

## 14. Files touched

New:

- `signal_engine/extras/auto.py` — state, executor, monitor, risk rails, events
- `tests/test_auto.py`
- `docs/auto-trading-plan.md` (this file)

Modified:

- `signal_engine/config.py` — `trading.auto` defaults
- `signal_engine/api.py` — `/trade/auto*` routes; start/stop executor in `serve`
- `signal_engine/extras/binance.py` — OCO, orders, trades, exchange info, rounding
- `signal_engine/extras/trading.py` — reuse gates; expose a `live_order()` path used by auto
- `app/www/api.js`, `app/www/app.js`, `app/www/index.html`, `app/www/sw.js`
- `app/package.json`, `app/android/app/build.gradle` — version bump for the UI release

`data/auto.db` is created on first run and must be included in backups (it is separate from `paper.db`).

---

## 15. Open decisions (need your call before Phase 1 starts)

1. Risk values for Phase 1 paper: default $5 risk / 2 open positions / $20 daily loss — OK or tighter?
2. Crypto-only in v1 (Binance spot, BTC/ETH/SOL) — OK?
3. Should daily-loss-limit hit also **flatten** open positions, or only stop new entries?
4. Arm duration default: 8 hours (survives restart) — OK?
5. Do you want the auto event log on the Trades tab only, or also a Telegram copy once Telegram is reachable?

---

## 16. Non-goals (v1)

- Futures, margin, leverage, shorts
- Solana/Base/Ethereum DEX execution (scanner/paper could come later as separate adapters)
- Martingale / averaging down / increasing size after losses
- Multiple exchanges or arbitrage
- Any change to the existing safety rule that live requires env + config + typed confirmation

from __future__ import annotations

import copy
import json
import os
from typing import Optional

DEFAULTS = {
    "db_path": "signals.db",
    "cache_dir": "data/cache",
    "min_confidence": 55.0,
    "fee_bps": 0.0,
    "strategy_params": {},
    "scan": {
        "lookback_bars": 4,
        "max_age_minutes": 120,
        "candles": 300,
        "interval_seconds": 300,
        "workers": 6,
        "markets": {
            "crypto": {
                "all_symbols": True,
                "universe_ttl": 21600,
                "new_listing_days": 45,
                "max_symbols": 0,
                "exclude": [],
                "symbols": [
                    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
                    "ADAUSDT", "DOGEUSDT", "AVAXUSDT", "LINKUSDT", "DOTUSDT",
                    "LTCUSDT", "BCHUSDT", "TRXUSDT", "NEARUSDT", "SUIUSDT",
                    "APTUSDT", "ARBUSDT", "OPUSDT", "INJUSDT", "ATOMUSDT",
                    "FILUSDT", "ETCUSDT", "XLMUSDT", "HBARUSDT", "ICPUSDT",
                    "UNIUSDT", "AAVEUSDT", "POLUSDT", "PEPEUSDT", "SEIUSDT",
                ],
                "timeframe": "1h",
                "strategy": "sweep_reversal",
                "lookback_bars": 4,
                "candles": 400,
            },
            "forex": {
                "symbols": [
                    "EURUSD", "GBPUSD", "USDJPY", "USDCHF", "USDCAD",
                    "AUDUSD", "NZDUSD",
                    "EURGBP", "EURJPY", "GBPJPY", "EURCHF", "AUDJPY",
                    "GBPCHF", "EURAUD", "EURCAD", "NZDCAD", "AUDNZD",
                    "GBPCAD",
                ],
                "timeframe": "1h",
                "lookback_bars": 3,
            },
            "stocks": {
                "symbols": [
                    "AAPL", "MSFT", "NVDA", "TSLA", "AMZN", "GOOGL",
                    "META", "AMD", "NFLX", "AVGO",
                    "JPM", "BAC", "V", "MA", "WMT", "COST", "XOM", "CVX",
                    "JNJ", "PFE", "UNH", "LLY", "ORCL", "CRM", "ADBE",
                    "INTC", "QCOM", "MU", "DIS", "KO",
                ],
                "timeframe": "5m",
                "lookback_bars": 12,
            },
        },
    },
    "api": {
        "host": "127.0.0.1",
        "port": 8765,
        "api_key": "",
        "cors_origin": "*",
    },
    "extras": {
        "workspace": "",
        "sec_user_agent": "",
        "news_tickers": ["SPY", "QQQ", "BTC-USD"],
        "analyst_tickers": ["SPY", "QQQ", "AAPL", "NVDA", "MSFT"],
        "ttl": {"news": 180, "analyst": 21600, "pelosi": 1800},
    },
    "trading": {
        "db_path": "data/paper.db",
        "budget": 1000.0,
        "max_loss_per_trade_usd": 20.0,
        "max_position_pct": 50.0,
        "max_order_usd": 500.0,
        "cash_buffer_pct": 10.0,
        "allow_live": False,
        "flat_by": "15:55",
    },
    "telegram": {
        "enabled": False,
        "bot_token": "",
        "chat_id": "",
        "max_per_run": 10,
    },
}

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif isinstance(value, list) and isinstance(out.get(key), dict) \
                and all(isinstance(item, dict) for item in value):
            # A scan market can list several timeframe specs. The first one
            # keeps the default universe settings (all_symbols, majors
            # fallback) that the single-dict form used to inherit.
            head = _merge(out[key], value[0] if value else {})
            out[key] = [head] + [copy.deepcopy(item) for item in value[1:]]
        else:
            out[key] = copy.deepcopy(value)
    return out


def _apply_env(cfg: dict) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if token:
        cfg["telegram"]["bot_token"] = token
        cfg["telegram"]["enabled"] = True
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if chat_id:
        cfg["telegram"]["chat_id"] = chat_id
    api_key = os.environ.get("SIGNAL_API_KEY")
    if api_key:
        cfg["api"]["api_key"] = api_key
    port = os.environ.get("SIGNAL_API_PORT")
    if port:
        cfg["api"]["port"] = int(port)


def load_config(path: Optional[str] = None) -> dict:
    cfg = _merge(DEFAULTS, {})
    candidate = path or os.environ.get("SIGNAL_ENGINE_CONFIG") or DEFAULT_CONFIG_PATH
    if candidate and os.path.exists(candidate):
        with open(candidate, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            cfg = _merge(cfg, loaded)
    _apply_env(cfg)
    return cfg

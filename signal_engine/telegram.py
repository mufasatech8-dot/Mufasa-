from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .store import list_signals, mark_delivered

API_URL = "https://api.telegram.org/bot%s/sendMessage"


class DeliveryError(RuntimeError):
    pass


def _num(value: float) -> str:
    text = ("%.8f" % float(value)).rstrip("0").rstrip(".")
    return text or "0"


def format_signal(signal: dict) -> str:
    entry = float(signal["entry"])
    stop = float(signal["sl"])
    risk_pct = (entry - stop) / entry * 100 if entry else 0.0
    lines = [
        "%s %s | %s | %s"
        % (signal["symbol"], signal.get("side", "long"),
           signal["market"], signal["timeframe"]),
        "strategy: %s | confidence %.1f%%"
        % (signal["strategy"], float(signal["confidence"])),
        "entry %s" % _num(entry),
        "stop %s (-%.2f%%)" % (_num(stop), risk_pct),
        "tp1 %s" % _num(signal["tp1"]),
        "tp2 %s" % _num(signal["tp2"]),
        "%s" % signal["created_at"],
    ]
    return "\n".join(lines)


def _redact(text: str, token: str) -> str:
    text = str(text)
    return text.replace(token, "***") if token else text


def send_message(bot_token: str, chat_id: str, text: str,
                 transport=None, timeout: int = 15) -> dict:
    """Send one Telegram message. ``transport`` exists for tests."""
    if transport is not None:
        return transport(bot_token, chat_id, text)

    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }).encode("utf-8")
    request = urllib.request.Request(
        API_URL % bot_token,
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8") or "{}")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise DeliveryError(_redact("telegram: %s" % exc, bot_token))
    if not body.get("ok"):
        raise DeliveryError(_redact("telegram: %s" % body.get("description", body),
                                    bot_token))
    return body


def telegram_ready(cfg: dict) -> bool:
    telegram = cfg.get("telegram") or {}
    return bool(telegram.get("enabled")
                and str(telegram.get("bot_token") or "").strip()
                and str(telegram.get("chat_id") or "").strip())


def deliver_pending(cfg: dict, transport=None, limit=None) -> dict:
    """Send stored signals that have not been delivered yet, oldest first."""
    telegram = cfg.get("telegram") or {}
    token = str(telegram.get("bot_token") or "").strip()
    chat_id = str(telegram.get("chat_id") or "").strip()
    if not telegram.get("enabled"):
        return {"status": "disabled", "sent": 0, "failed": 0, "errors": []}
    if not token or not chat_id:
        return {"status": "unconfigured", "sent": 0, "failed": 0,
                "errors": ["telegram bot_token/chat_id missing"]}

    max_per_run = int(limit if limit is not None
                      else telegram.get("max_per_run", 10))
    rows = list_signals(cfg["db_path"], limit=max_per_run, status="active",
                        undelivered=True)
    sent = 0
    failed = 0
    errors = []
    for row in reversed(rows):
        try:
            send_message(token, chat_id, format_signal(row), transport=transport)
        except Exception as exc:
            failed += 1
            errors.append({"id": row["id"], "error": _redact(exc, token)})
            continue
        mark_delivered(cfg["db_path"], [row["id"]],
                       time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        sent += 1
    return {"status": "ok", "sent": sent, "failed": failed, "errors": errors}

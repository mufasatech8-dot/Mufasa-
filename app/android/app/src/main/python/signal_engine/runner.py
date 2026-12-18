from __future__ import annotations

import time

from .config import load_config
from .engine import scan_configured
from .telegram import deliver_pending, telegram_ready


def run_once(cfg: dict, offline: bool = False, dry_run: bool = False,
             out=print) -> dict:
    scanned = scan_configured(cfg, offline=offline)
    new = sum(1 for item in scanned if item.get("new"))
    if dry_run:
        delivery = {"status": "dry-run", "sent": 0, "failed": 0, "errors": []}
    elif not telegram_ready(cfg):
        delivery = {"status": "disabled", "sent": 0, "failed": 0, "errors": []}
    else:
        delivery = deliver_pending(cfg)
    out("scan %d signal(s), %d new | telegram %s, sent %d, failed %d"
        % (len(scanned), new, delivery["status"], delivery["sent"],
           delivery["failed"]))
    return {"scanned": len(scanned), "new": new, "delivery": delivery}


def run_forever(cfg: dict, interval: int = None, offline: bool = False,
                dry_run: bool = False, max_iterations: int = None,
                out=print) -> dict:
    if interval is None:
        interval = int((cfg.get("scan") or {}).get("interval_seconds", 300))
    interval = max(0, int(interval))
    out("bot loop every %ds (Ctrl-C to stop)" % interval)
    runs = 0
    last = {}
    try:
        while max_iterations is None or runs < max_iterations:
            try:
                last = run_once(cfg, offline=offline, dry_run=dry_run, out=out)
            except Exception as exc:
                out("error: %s" % exc)
                last = {"error": str(exc)}
            runs += 1
            if max_iterations is not None and runs >= max_iterations:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        out("stopped")
    return {"runs": runs, "last": last}

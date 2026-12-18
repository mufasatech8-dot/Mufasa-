from __future__ import annotations

import threading
import time
import traceback
import uuid

from .engine import scan_configured


class ScanManager:
    """Run one full-market scan in the background and report progress.

    A 400-coin scan is too slow for a mobile request timeout, so the API
    starts a job and the app polls ``/scan/status`` instead.
    """

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._job = None

    def _snapshot(self) -> dict:
        if not self._job:
            return {"state": "idle"}
        job = dict(self._job)
        job["elapsed_seconds"] = round(
            (job.get("finished_at") or time.time()) - job["started_at"], 1)
        return job

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot()

    def start(self, lookback=None, offline: bool = False) -> dict:
        with self._lock:
            if self._job and self._job["state"] == "running":
                return self._snapshot()
            job_id = uuid.uuid4().hex[:10]
            self._job = {
                "id": job_id,
                "state": "running",
                "started_at": time.time(),
                "finished_at": None,
                "done": 0,
                "total": 0,
                "symbol": "",
                "count": 0,
                "new": 0,
                "message": "",
            }
        thread = threading.Thread(
            target=self._run, args=(job_id, lookback, offline), daemon=True,
        )
        thread.start()
        return self.snapshot()

    def _update(self, job_id: str, **fields) -> None:
        with self._lock:
            if self._job and self._job["id"] == job_id:
                self._job.update(fields)

    def _run(self, job_id: str, lookback, offline: bool) -> None:
        def progress(done, total, symbol):
            self._update(job_id, done=done, total=total, symbol=symbol)

        try:
            signals = scan_configured(
                self.cfg, lookback_bars=lookback, offline=offline,
                progress=progress,
            )
            with self._lock:
                total = (self._job or {}).get("total") or 0
            self._update(
                job_id, state="done",
                done=total, total=total,
                count=len(signals),
                new=sum(1 for item in signals if item.get("new")),
                finished_at=time.time(), message="",
            )
        except Exception as exc:
            traceback.print_exc()
            self._update(
                job_id, state="error", message=str(exc),
                finished_at=time.time(),
            )

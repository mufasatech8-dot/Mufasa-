"""Embedded MUFASA signal API for the Android application."""
from __future__ import annotations

import os
import threading

_server = None
_server_thread = None
_started = False
_lock = threading.Lock()


def start(files_dir: str) -> str:
    """Start the existing Python API bound to Android loopback only."""
    global _server, _server_thread, _started
    with _lock:
        if _started:
            return "already-running"
        os.makedirs(files_dir, exist_ok=True)
        os.chdir(files_dir)
        from signal_engine.config import load_config
        from signal_engine.api import make_server
        from signal_engine.extras import auto

        cfg = load_config()
        cfg["db_path"] = os.path.join(files_dir, "signals.db")
        cfg["cache_dir"] = os.path.join(files_dir, "cache")
        cfg.setdefault("trading", {})["db_path"] = os.path.join(files_dir, "paper.db")
        auto_cfg = cfg.get("trading", {}).get("auto") or {}
        if auto_cfg.get("db_path"):
            auto_cfg["db_path"] = os.path.join(files_dir, "auto.db")
        cfg.setdefault("api", {})["host"] = "127.0.0.1"
        cfg["api"]["port"] = 8765
        os.makedirs(cfg["cache_dir"], exist_ok=True)

        _server = make_server(cfg, host="127.0.0.1", port=8765)
        _server_thread = threading.Thread(
            target=_server.serve_forever, daemon=True, name="mufasa-local-api"
        )
        _server_thread.start()
        if auto_cfg.get("enabled"):
            auto.start(cfg)
        _started = True
        return "started"


def stop() -> None:
    global _server, _server_thread, _started
    with _lock:
        try:
            from signal_engine.extras import auto
            stopped = auto.stop(timeout=5.0)
            if not stopped:
                print("MUFASA: auto worker did not stop within timeout", flush=True)
        except Exception as exc:
            print("MUFASA: auto worker shutdown error: %s" % exc, flush=True)

        if _server is not None:
            _server.shutdown()
            _server.server_close()
            _server = None

        if _server_thread and _server_thread.is_alive():
            _server_thread.join(timeout=5.0)

        _server_thread = None
        _started = False

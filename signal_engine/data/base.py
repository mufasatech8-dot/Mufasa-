from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Optional

USER_AGENT = "signal-engine/0.1 (Mufasa mufasatech8@gmail.com)"


class DataError(RuntimeError):
    pass


def http_json(url: str, timeout: int = 20, retries: int = 2,
              headers: Optional[dict] = None) -> dict:
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    }
    if headers:
        request_headers.update(headers)

    last_error = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=request_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise DataError(str(last_error))

export class ApiError extends Error {
  constructor(message, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export class Api {
  constructor({ baseUrl, apiKey }) {
    const list = String(baseUrl || "")
      .split(",")
      .map((item) => item.trim().replace(/\/+$/, ""))
      .filter(Boolean);
    this.candidates = list.length ? [...new Set(list)] : [""];
    this.apiKey = (apiKey || "").trim();
  }

  get baseUrl() {
    return this.candidates[0];
  }

  async _request(path, options = {}) {
    const budget = options.timeout || 12000;
    let lastError = null;
    for (let index = 0; index < this.candidates.length; index += 1) {
      const base = this.candidates[index];
      const isLast = index === this.candidates.length - 1;
      try {
        // Long-running calls (news, analyst, candles) keep their full budget; a
        // quick failover is only worth it for the short ones.
        const timeout = isLast || budget >= 20000 ? budget : 6000;
        const data = await this._attempt(base, path, options, timeout);
        if (index > 0) {
          this.candidates = [base, ...this.candidates.filter((item) => item !== base)];
        }
        return data;
      } catch (error) {
        lastError = error;
        // Only a dead address is worth retrying elsewhere; a real HTTP error
        // means the server answered, so surface it.
        if (error.status) throw error;
      }
    }
    throw lastError;
  }

  async _attempt(base, path, options, timeout) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);
    const headers = { Accept: "application/json", ...(options.headers || {}) };
    if (this.apiKey) headers["X-API-Key"] = this.apiKey;
    if (options.body) headers["Content-Type"] = "application/json";

    try {
      const response = await fetch(base + path, {
        ...options,
        headers,
        signal: controller.signal,
      });
      const text = await response.text();
      let data = null;
      if (text) {
        try {
          data = JSON.parse(text);
        } catch {
          throw new ApiError("Server ne JSON nahi bheja", response.status);
        }
      }
      if (!response.ok) {
        const message = (data && data.error) || `HTTP ${response.status}`;
        throw new ApiError(message, response.status);
      }
      return data;
    } catch (error) {
      if (error.name === "AbortError") {
        throw new ApiError("Timeout: server jawab nahi de raha");
      }
      if (error instanceof ApiError) throw error;
      throw new ApiError("Server se connect nahi ho saka");
    } finally {
      clearTimeout(timer);
    }
  }

  health() {
    return this._request("/health");
  }

  candles({ market = "crypto", symbol, interval = "15m", limit = 160 } = {}) {
    const params = new URLSearchParams({
      market, symbol, interval, limit: String(limit),
    });
    return this._request(`/candles?${params.toString()}`, { timeout: 20000 });
  }

  signals({ market, status, limit = 100, undelivered = false } = {}) {
    const params = new URLSearchParams();
    if (market && market !== "all") params.set("market", market);
    if (status) params.set("status", status);
    if (undelivered) params.set("undelivered", "1");
    params.set("limit", String(limit));
    return this._request(`/signals?${params.toString()}`);
  }

  signal(id) {
    return this._request(`/signals/${encodeURIComponent(id)}`);
  }

  setStatus(id, status) {
    return this._request(`/signals/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    });
  }

  scanStart(lookback = null) {
    return this._request("/scan", {
      method: "POST",
      body: JSON.stringify(lookback ? { lookback } : {}),
      timeout: 30000,
    });
  }

  scanStatus() {
    return this._request("/scan/status", { timeout: 15000 });
  }

  coins({ limit = 500, newOnly = false } = {}) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (newOnly) params.set("new", "1");
    return this._request(`/coins?${params.toString()}`);
  }

  news({ symbols = [], hours = 48, all = false, refresh = false } = {}) {
    const params = new URLSearchParams({ hours: String(hours) });
    if (symbols.length) params.set("symbols", symbols.join(","));
    if (all) params.set("all", "1");
    if (refresh) params.set("refresh", "1");
    return this._request(`/intel/news?${params.toString()}`, { timeout: 150000 });
  }

  analyst({ symbols = [], quarters = 6, refresh = false } = {}) {
    const params = new URLSearchParams({ quarters: String(quarters) });
    if (symbols.length) params.set("symbols", symbols.join(","));
    if (refresh) params.set("refresh", "1");
    return this._request(`/intel/analyst?${params.toString()}`, { timeout: 180000 });
  }

  pelosi({ limit = 40, refresh = false } = {}) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (refresh) params.set("refresh", "1");
    return this._request(`/intel/pelosi?${params.toString()}`, { timeout: 150000 });
  }

  tradeStatus() {
    return this._request("/trade/status");
  }

  tradeAccount(broker = "paper") {
    return this._request(`/trade/account?broker=${encodeURIComponent(broker)}`);
  }

  tradePlan(signalId) {
    return this._request("/trade/plan", {
      method: "POST",
      body: JSON.stringify({ signal_id: signalId }),
    });
  }

  tradeOrder({ signalId, qty = null, confirm, mode = "paper", side = "buy" }) {
    return this._request("/trade/order", {
      method: "POST",
      body: JSON.stringify({ signal_id: signalId, qty, confirm, mode, side }),
      timeout: 30000,
    });
  }

  resetPaper() {
    return this._request("/trade/reset", {
      method: "POST",
      body: JSON.stringify({ confirm: "RESET" }),
    });
  }

  paperBackups() {
    return this._request("/trade/backups");
  }

  restorePaper(backup = "") {
    return this._request("/trade/restore", {
      method: "POST",
      body: JSON.stringify({ confirm: "RESTORE", backup }),
    });
  }

  autoStatus() {
    return this._request("/trade/auto");
  }

  autoArm({ confirm, minutes = null, mode = "paper" } = {}) {
    return this._request("/trade/auto/arm", {
      method: "POST",
      body: JSON.stringify({ confirm, minutes, mode }),
    });
  }

  autoDisarm() {
    return this._request("/trade/auto/disarm", {
      method: "POST",
      body: JSON.stringify({ confirm: "DISARM" }),
    });
  }

  autoFlatten() {
    return this._request("/trade/auto/flatten", {
      method: "POST",
      body: JSON.stringify({ confirm: "FLATTEN" }),
      timeout: 30000,
    });
  }

  skills() {
    return this._request("/skills");
  }
}

import { DEFAULT_SERVER_URL } from "./env.js";

const STORAGE_KEY = "mufasa-settings-v1";

export function isNative() {
  return Boolean(window.Capacitor && window.Capacitor.isNativePlatform
    && window.Capacitor.isNativePlatform());
}

function defaultBaseUrl() {
  if (isNative()) return DEFAULT_SERVER_URL || "http://127.0.0.1:8765";
  const { protocol, hostname, port } = window.location;
  if (!/^https?:$/.test(protocol)) return "http://127.0.0.1:8765";
  if (!hostname || hostname === "localhost" || hostname === "127.0.0.1") {
    return "http://127.0.0.1:8765";
  }
  const apiPort = port && port !== "8765" ? "8765" : (port || "8765");
  return `${protocol}//${hostname}:${apiPort}`;
}

export function defaultSettings() {
  const native = isNative();
  return {
    baseUrl: native ? "http://127.0.0.1:8765" : defaultBaseUrl(),
    apiKey: "",
    refreshSeconds: 60,
    // Standalone Android uses its embedded engine; no laptop/LAN setup needed.
    configured: native,
  };
}

export function loadSettings() {
  const defaults = defaultSettings();
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return defaults;
    const saved = JSON.parse(raw);
    // Migrate older Android installs which stored laptop/LAN URLs or an
    // incomplete setup flag. Native standalone builds always use loopback.
    if (isNative()) {
      return {
        ...defaults,
        ...saved,
        baseUrl: "http://127.0.0.1:8765",
        configured: true,
        refreshSeconds: Number(saved.refreshSeconds) || defaults.refreshSeconds,
      };
    }
    return {
      ...defaults,
      ...saved,
      refreshSeconds: Number(saved.refreshSeconds) || defaults.refreshSeconds,
    };
  } catch {
    return defaults;
  }
}

export function normalizeBaseUrl(raw) {
  const list = String(raw || "")
    .split(",")
    .map((item) => item.trim().replace(/\/+$/, ""))
    .filter(Boolean);
  return [...new Set(list)].join(", ");
}

export function saveSettings(settings) {
  const clean = {
    baseUrl: normalizeBaseUrl(settings.baseUrl),
    apiKey: String(settings.apiKey || "").trim(),
    refreshSeconds: Number(settings.refreshSeconds) || 60,
    configured: Boolean(settings.configured),
  };
  localStorage.setItem(STORAGE_KEY, JSON.stringify(clean));
  return clean;
}

export function cacheSignals(signals) {
  try {
    localStorage.setItem("mufasa-signals-cache-v1", JSON.stringify({
      at: Date.now(),
      signals,
    }));
  } catch {
    /* storage full or blocked */
  }
}

export function readCachedSignals() {
  try {
    const raw = localStorage.getItem("mufasa-signals-cache-v1");
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed.signals) ? parsed : null;
  } catch {
    return null;
  }
}

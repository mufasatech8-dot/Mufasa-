export function fmtPrice(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const abs = Math.abs(number);
  let digits;
  if (abs >= 1000) digits = 2;
  else if (abs >= 100) digits = 3;
  else if (abs >= 10) digits = 4;
  else if (abs >= 1) digits = 5;
  else digits = 6;
  const fixed = number.toFixed(digits);
  const trimmed = fixed.replace(/\.?0+$/, "");
  const [whole, fraction] = trimmed.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return fraction ? `${grouped}.${fraction}` : grouped;
}

export function riskPct(signal) {
  const entry = Number(signal.entry);
  const stop = Number(signal.sl);
  if (!entry) return 0;
  return ((entry - stop) / entry) * 100;
}

function parseDate(iso) {
  if (!iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function fmtDateTime(iso) {
  const date = parseDate(iso);
  if (!date) return "—";
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function timeAgo(iso) {
  const date = parseDate(iso);
  if (!date) return "—";
  const seconds = Math.round((Date.now() - date.getTime()) / 1000);
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  return `${days}d ago`;
}

export function statusLabel(status) {
  const labels = {
    active: "active",
    hit_tp1: "TP1 hit",
    hit_tp2: "TP2 hit",
    hit_sl: "SL hit",
    expired: "expired",
  };
  return labels[status] || status || "unknown";
}

export function planText(signal) {
  return [
    `${signal.symbol} ${signal.side || "long"} | ${signal.market} ${signal.timeframe}`,
    `entry ${fmtPrice(signal.entry)}`,
    `stop ${fmtPrice(signal.sl)} (-${riskPct(signal).toFixed(2)}%)`,
    `tp1 ${fmtPrice(signal.tp1)}`,
    `tp2 ${fmtPrice(signal.tp2)}`,
    `RR ${Number(signal.rr || 0).toFixed(2)} | confidence ${Number(signal.confidence || 0).toFixed(1)}%`,
    signal.created_at,
  ].join("\n");
}

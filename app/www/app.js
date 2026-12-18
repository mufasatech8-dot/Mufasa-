import { Api } from "./api.js";
import { APP_VERSION } from "./env.js";
import { isNative, loadSettings, saveSettings, cacheSignals, readCachedSignals } from "./settings.js";
import { fmtPrice, riskPct, fmtDateTime, timeAgo, statusLabel, planText } from "./format.js";

const STATUS_ACTIONS = [
  ["active", "Active"],
  ["hit_tp1", "TP1 hit"],
  ["hit_tp2", "TP2 hit"],
  ["hit_sl", "SL hit"],
];

const state = {
  settings: loadSettings(),
  api: null,
  all: [],
  loading: false,
  scanning: false,
  scanTimer: null,
  error: "",
  route: "signals",
  market: "all",
  query: "",
  historyStatus: "",
  selected: null,
  known: null,
  newCount: 0,
  pollTimer: null,
  offline: false,
  universe: null,
  intel: {
    tab: "news",
    loading: { news: false, earnings: false, congress: false },
    error: { news: "", earnings: "", congress: "" },
    data: { news: null, earnings: null, congress: null },
  },
  trade: {
    status: null,
    account: null,
    skills: null,
    loading: false,
    pending: null,
    pendingTimer: null,
  },
  auto: {
    status: null,
    loading: false,
    error: "",
    timer: null,
  },
  chart: { overlay: null, timer: null, key: null, resize: null, rows: null, levels: null },
};

const $ = (id) => document.getElementById(id);

const els = {
  conn: $("conn"),
  refresh: $("refresh"),
  scanBtn: $("scan"),
  setup: $("setup-banner"),
  setupBtn: $("banner-settings"),
  errorBanner: $("error-banner"),
  errorText: $("error-text"),
  errorRetry: $("error-retry"),
  signalList: $("signal-list"),
  signalsEmpty: $("signals-empty"),
  marketFilter: $("market-filter"),
  search: $("signal-search"),
  newBanner: $("new-banner"),
  historyList: $("history-list"),
  historyEmpty: $("history-empty"),
  historyStatus: $("history-status"),
  viewSignals: $("view-signals"),
  viewHistory: $("view-history"),
  viewIntel: $("view-intel"),
  viewTrades: $("view-trades"),
  viewSettings: $("view-settings"),
  tabs: Array.from(document.querySelectorAll(".tab")),
  universeLabel: $("universe-label"),
  scanProgress: $("scan-progress"),
  scanFill: $("scan-fill"),
  scanText: $("scan-text"),
  intelTabs: $("intel-tabs"),
  intelBody: $("intel-body"),
  intelEmpty: $("intel-empty"),
  intelUpdated: $("intel-updated"),
  intelRefresh: $("intel-refresh"),
  tradeStats: $("trade-stats"),
  tradePositions: $("trade-positions"),
  tradePositionsEmpty: $("trade-positions-empty"),
  tradeOrders: $("trade-orders"),
  tradeOrdersEmpty: $("trade-orders-empty"),
  tradeMode: $("trade-mode"),
  paperReset: $("paper-reset"),
  paperRestore: $("paper-restore"),
  paperResetWord: $("paper-reset-word"),
  paperBackupNote: $("paper-backup-note"),
  autoMode: $("auto-mode"),
  autoStats: $("auto-stats"),
  autoOpen: $("auto-open"),
  autoNote: $("auto-note"),
  autoWord: $("auto-word"),
  autoArm: $("auto-arm"),
  autoDisarm: $("auto-disarm"),
  autoFlatten: $("auto-flatten"),
  autoEvents: $("auto-events"),
  tradingInfo: $("trading-info"),
  tabBadge: $("tab-badge"),
  form: $("settings-form"),
  setBase: $("set-base"),
  setKey: $("set-key"),
  setInterval: $("set-interval"),
  testBtn: $("test-conn"),
  settingsMsg: $("settings-msg"),
  enableNotify: $("enable-notify"),
  modal: $("modal"),
  modalSheet: $("modal-sheet"),
  appVersion: $("app-version"),
  toast: $("toast"),
};

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "style") node.setAttribute("style", value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}

let toastTimer = null;
function toast(message) {
  els.toast.textContent = message;
  els.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { els.toast.hidden = true; }, 3400);
}

function setConn(kind, label) {
  els.conn.className = `conn ${kind}`;
  els.conn.querySelector("span").textContent = label;
}

function showError(message) {
  els.errorText.textContent = message;
  els.errorBanner.hidden = false;
}

function hideError() {
  els.errorBanner.hidden = true;
}

const STRATEGY_LABELS = {
  v4_scalp: "V4 SCALP",
  sweep_reversal: "SWEEP",
  trend_breakout: "BREAKOUT",
  session_breakout: "SESSION",
  orb: "ORB",
};

function strategyLabel(name) {
  return STRATEGY_LABELS[name] || String(name || "engine").toUpperCase();
}

function cardTitle(row) {
  return `${row.symbol} ${row.side || "long"} · ${row.market} ${row.timeframe}`;
}

function signalCard(row) {
  const confidence = Math.max(0, Math.min(100, Number(row.confidence) || 0));
  const risk = riskPct(row);

  const card = h("article", {
    class: "card",
    role: "button",
    tabindex: "0",
    "aria-label": cardTitle(row),
  },
    h("div", { class: "card-top" },
      h("div", { class: "sym", text: row.symbol }),
      h("div", { class: "tags" },
        h("span", { class: `tag market-${row.market}`, text: row.market }),
        h("span", { class: "tag", text: row.timeframe }),
        h("span", { class: "tag strategy", text: strategyLabel(row.strategy) }),
        h("span", { class: `tag side${row.side === "short" ? " short" : ""}`, text: row.side || "long" }),
        Array.isArray(row.tags) && row.tags.includes("new_listing")
          ? h("span", { class: "tag new", text: "new" }) : null
      )
    ),
    h("div", { class: "conf" },
      h("div", { class: "conf-bar" }, h("i", { style: `width:${confidence}%` })),
      h("b", { text: `${confidence.toFixed(0)}%` })
    ),
    h("div", { class: "levels" },
      h("div", {}, h("label", { text: "entry" }), h("b", { text: fmtPrice(row.entry) })),
      h("div", { class: "stop" }, h("label", { text: "stop" }), h("b", { text: fmtPrice(row.sl) })),
      h("div", { class: "tp" }, h("label", { text: "tp1" }), h("b", { text: fmtPrice(row.tp1) })),
      h("div", { class: "tp" }, h("label", { text: "tp2" }), h("b", { text: fmtPrice(row.tp2) }))
    ),
    h("div", { class: "card-foot" },
      h("span", { class: `status ${row.status}`, text: statusLabel(row.status) }),
      h("span", { class: "rr", text: `RR ${Number(row.rr || 0).toFixed(2)}` }),
      h("span", { class: "rr", text: `risk ${risk.toFixed(2)}%` }),
      h("span", { class: "time", text: timeAgo(row.created_at), title: fmtDateTime(row.created_at) })
    )
  );

  const open = () => openModal(row);
  card.addEventListener("click", open);
  card.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      open();
    }
  });
  return card;
}

function activeRows() {
  const query = state.query.trim().toUpperCase();
  return state.all.filter((row) => row.status === "active"
    && (state.market === "all" || row.market === state.market)
    && (!query || String(row.symbol).toUpperCase().includes(query)));
}

function historyRows() {
  return state.all.filter((row) => !state.historyStatus || row.status === state.historyStatus);
}

function renderSignals() {
  const rows = activeRows();
  els.signalList.replaceChildren(...rows.map(signalCard));
  els.signalsEmpty.hidden = rows.length > 0;
  if (rows.length === 0) {
    const title = els.signalsEmpty.querySelector("h2");
    const text = els.signalsEmpty.querySelector("p");
    if (state.query.trim()) {
      title.textContent = "Is search ka signal nahi";
      text.textContent = "Coin ka naam check karein ya search clear karein.";
    } else {
      title.textContent = "Koi active signal nahi";
      text.textContent = "Jab engine ko setup milega, card yahan aa jayega. Auto-refresh on hai.";
    }
  }
}

function renderHistory() {
  const rows = historyRows();
  els.historyList.replaceChildren(...rows.map(signalCard));
  els.historyEmpty.hidden = rows.length > 0;
}

function renderBadge() {
  if (state.newCount > 0) {
    els.tabBadge.textContent = String(state.newCount);
    els.tabBadge.hidden = false;
    els.newBanner.hidden = false;
    els.newBanner.textContent = `${state.newCount} naya signal — tap karke dekhein`;
  } else {
    els.tabBadge.hidden = true;
    els.newBanner.hidden = true;
  }
}

function renderSetupBanner() {
  els.setup.hidden = !(isNative() && !state.settings.configured);
}

async function loadUniverse() {
  try {
    const data = await state.api.coins({ limit: 2 });
    state.universe = data;
    renderUniverse();
  } catch {
    /* universe label is cosmetic; signals still work */
  }
}

function renderUniverse() {
  const data = state.universe;
  if (!data || !data.total) {
    els.universeLabel.hidden = true;
    return;
  }
  els.universeLabel.hidden = false;
  const fresh = Number(data.new_count) || 0;
  els.universeLabel.textContent = `${data.total} coins${fresh ? ` · ${fresh} new` : ""}`;
  els.universeLabel.title = data.source === "config"
    ? "Config list (exchange se connect nahi hua)"
    : "Binance USDT pairs";
}

function renderAll() {
  renderSignals();
  renderHistory();
  renderBadge();
  renderSetupBanner();
}

function detectNew(rows) {
  const ids = new Set(rows.map((row) => row.id));
  if (!state.known) {
    state.known = ids;
    return;
  }
  const fresh = rows.filter((row) => row.status === "active" && !state.known.has(row.id));
  state.known = ids;
  if (!fresh.length) return;
  state.newCount += fresh.length;
  toast(`${fresh.length} naya signal: ${fresh[0].symbol}`);
  notify(fresh[0]);
}

function notify(row) {
  try {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    if (!document.hidden) return;
    new Notification("Naya signal", {
      body: `${row.symbol} ${row.side || "long"} · entry ${fmtPrice(row.entry)}`,
      icon: "icons/icon-192.png",
      tag: "mufasa-signal",
    });
  } catch {
    /* notifications not available in this webview */
  }
}

async function refresh(manual = false) {
  if (state.loading) return;
  state.loading = true;
  els.refresh.classList.add("spinning");
  try {
    const data = await state.api.signals({ limit: 100 });
    const rows = Array.isArray(data && data.signals) ? data.signals : [];
    state.all = rows;
    state.offline = false;
    state.error = "";
    cacheSignals(rows);
    detectNew(rows);
    setConn("online", "live");
    hideError();
  } catch (error) {
    state.error = error.message;
    const cached = readCachedSignals();
    if (!state.all.length && cached) {
      state.all = cached.signals;
      state.offline = true;
      setConn("offline", "cached data");
    } else {
      setConn("error", "connection error");
    }
    if (manual || !state.all.length) showError(error.message);
  } finally {
    state.loading = false;
    els.refresh.classList.remove("spinning");
    renderAll();
  }
}

/* Modal */

function planRow(label, value, extraClass = "") {
  return h("div", { class: `plan-row ${extraClass}`.trim() },
    h("span", { text: label }),
    h("b", { text: value })
  );
}

function fmtQty(value) {
  const number = Number(value) || 0;
  if (number >= 1) return number.toLocaleString(undefined, { maximumFractionDigits: 4 });
  return String(Number(number.toPrecision(5)));
}

function sizeCell(label, value) {
  return h("div", { class: "size-cell" },
    h("label", { text: label }),
    h("b", { text: value })
  );
}

function tradeBox(row) {
  const box = h("div", { class: "trade-box" },
    h("h3", { text: "Paper trade" }),
    h("p", { class: "trade-note", text: "Server se size aa raha hai…" })
  );
  loadTradePlan(row, box);
  return box;
}

async function loadTradePlan(row, box) {
  try {
    const plan = await state.api.tradePlan(row.id);
    renderTradeBox(row, box, plan);
  } catch (error) {
    box.replaceChildren(
      h("h3", { text: "Paper trade" }),
      h("p", { class: "trade-note", text: `Size nahi mila: ${error.message}` })
    );
  }
}

function renderTradeBox(row, box, plan) {
  const sizing = plan.sizing || {};
  const buy = h("button", {
    class: "btn primary",
    type: "button",
    text: `Paper buy ${fmtQty(sizing.qty)}`,
    onclick: () => armOrder(row, "buy", sizing.qty, buy),
  });
  const sell = h("button", {
    class: "btn ghost",
    type: "button",
    text: "Paper sell",
    onclick: () => armOrder(row, "sell", sizing.qty, sell),
  });

  const children = [
    h("h3", { text: "Paper trade" }),
    h("div", { class: "size-grid" },
      sizeCell("Qty", fmtQty(sizing.qty)),
      sizeCell("Cost", `$${Number(sizing.cost || 0).toFixed(2)}`),
      sizeCell("Max risk", `$${Number(sizing.risk_usd || 0).toFixed(2)}`),
      sizeCell("Bound by", sizing.bound_by || "—")
    ),
    h("div", { class: "trade-actions" }, buy, sell),
    h("p", { class: "trade-note", text: "Pehla tap arm karta hai, doosra tap PAPER order bhejta hai. Sell tab kaam karega jab position khuli ho." })
  ];

  if (state.trade.status && state.trade.status.live_enabled) {
    children.push(h("button", {
      class: "btn danger modal-copy",
      type: "button",
      text: "Live order (real money)",
      onclick: () => confirmLive(row, sizing.qty),
    }));
  }

  if (state.trade.status && state.trade.status.binance_testnet_configured) {
    children.push(h("button", {
      class: "btn ghost modal-copy",
      type: "button",
      text: "Binance testnet order (no real money)",
      onclick: () => confirmTestnet(row, sizing.qty),
    }));
  }
  box.replaceChildren(...children);
}

function armOrder(row, side, qty, button) {
  const key = `${row.id}:${side}:${qty}`;
  if (state.trade.pending === key) {
    clearTimeout(state.trade.pendingTimer);
    state.trade.pending = null;
    button.classList.remove("confirming");
    submitOrder(row, side, qty, button);
    return;
  }
  state.trade.pending = key;
  const label = button.textContent;
  button.textContent = "Tap again to confirm";
  button.classList.add("confirming");
  clearTimeout(state.trade.pendingTimer);
  state.trade.pendingTimer = setTimeout(() => {
    state.trade.pending = null;
    button.textContent = label;
    button.classList.remove("confirming");
  }, 5000);
}

async function submitOrder(row, side, qty, button, mode = "paper", confirm = "PAPER") {
  button.disabled = true;
  try {
    const order = await state.api.tradeOrder({
      signalId: row.id, qty, side, mode, confirm,
    });
    const filled = order.order || {};
    const avg = filled.cummulativeQuoteQty && filled.executedQty
      ? Number(filled.cummulativeQuoteQty) / Number(filled.executedQty)
      : null;
    const price = order.price || filled.filled_avg_price || avg;
    toast(`${side === "buy" ? "Buy" : "Sell"} filled · ${fmtQty(order.qty)} ${order.symbol || row.symbol}${price ? ` @ ${fmtPrice(price)}` : ""}`);
    await loadTradeAccount();
    if (state.selected && state.selected.id === row.id) fillSheet(state.selected);
  } catch (error) {
    toast(`Order nahi hua: ${error.message}`);
    button.disabled = false;
    button.classList.remove("confirming");
  }
}

function liveMode() {
  const brokers = (state.trade.status && state.trade.status.live_brokers) || [];
  return brokers.includes("binance-live") ? "binance-live" : "live";
}

function confirmLive(row, qty) {
  const typed = window.prompt(
    `LIVE order — real money.\n${row.symbol}, qty ${fmtQty(qty)}.\nConfirm ke liye LIVE likhein:`);
  if (typed === null) return;
  if (typed.trim().toUpperCase() !== "LIVE") {
    toast("Live order cancel ho gaya");
    return;
  }
  const button = h("button", { type: "button" });
  submitOrder(row, "buy", qty, button, liveMode(), "LIVE");
}

function confirmTestnet(row, qty) {
  const typed = window.prompt(
    `Binance testnet order — asli paisa nahi lagega.\n${row.symbol}, qty ${fmtQty(qty)}.\nConfirm ke liye TESTNET likhein:`);
  if (typed === null) return;
  if (typed.trim().toUpperCase() !== "TESTNET") {
    toast("Testnet order cancel ho gaya");
    return;
  }
  const button = h("button", { type: "button" });
  submitOrder(row, "buy", qty, button, "binance-testnet", "TESTNET");
}

function fillSheet(row) {
  const risk = riskPct(row);
  const close = h("button", {
    class: "sheet-close",
    type: "button",
    "aria-label": "Close",
    text: "×",
    onclick: closeModal,
  });

  const actions = STATUS_ACTIONS.map(([status, label]) => h("button", {
    class: `btn${status === row.status ? " primary" : " ghost"}`,
    type: "button",
    text: label,
    onclick: () => changeStatus(row, status),
  }));

  const copy = h("button", {
    class: "btn ghost modal-copy",
    type: "button",
    text: "Copy plan",
    onclick: () => copyPlan(row),
  });

  const nodes = [
    h("div", { class: "sheet-head" },
      h("div", {},
        h("h2", { id: "modal-title", text: row.symbol }),
        h("p", { class: "sub", text: `${row.side || "long"} · ${row.market} · ${row.timeframe} · ${strategyLabel(row.strategy)} · ${fmtDateTime(row.created_at)}` })
      ),
      close
    ),
    h("div", { class: "plan" },
      planRow("Entry", fmtPrice(row.entry)),
      planRow("Stop", `${fmtPrice(row.sl)}  (-${risk.toFixed(2)}%)`, "stop"),
      planRow("Target 1", fmtPrice(row.tp1), "tp"),
      planRow("Target 2", fmtPrice(row.tp2), "tp"),
      planRow("Strategy", strategyLabel(row.strategy)),
      planRow("Reward : risk", `${Number(row.rr || 0).toFixed(2)}R`),
      planRow("Confidence", `${Number(row.confidence || 0).toFixed(1)}%`)
    ),
    tradeBox(row),
    h("button", {
      class: "btn ghost modal-copy",
      type: "button",
      text: "Live chart",
      onclick: () => openChart(row),
    }),
    h("div", { class: "status-actions" }, actions),
    copy
  ];
  if (row.note) {
    nodes.splice(3, 0, h("p", { class: "modal-note", text: row.note }));
  }
  els.modalSheet.replaceChildren(...nodes);
}

function openModal(row) {
  state.selected = row;
  fillSheet(row);
  els.modal.hidden = false;
  document.body.style.overflow = "hidden";
  history.pushState({ modal: row.id }, "");
}

function closeModal(fromPop = false) {
  if (els.modal.hidden) return;
  els.modal.hidden = true;
  state.selected = null;
  document.body.style.overflow = "";
  if (!fromPop && history.state && history.state.modal) history.back();
}

/* Live chart */

const CHART_INTERVALS = { crypto: "15m", stocks: "5m", forex: "1h" };

function fmtAxis(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const abs = Math.abs(number);
  if (abs >= 1 || abs === 0) return fmtPrice(number);
  const digits = Math.min(12, Math.max(2, Math.ceil(-Math.log10(abs)) + 4));
  return number.toFixed(digits).replace(/0+$/, "").replace(/\.$/, "");
}

function levelChip(label, value, tone) {
  return h("span", { class: tone, text: value ? `${label} ${fmtAxis(value)}` : `${label} —` });
}

function openChart(row) {
  closeChart();
  const market = row.market || "crypto";
  const interval = row.timeframe || CHART_INTERVALS[market] || "15m";
  const levels = {
    entry: Number(row.entry || row.avg_price) || null,
    sl: Number(row.sl) || null,
    tp1: Number(row.tp1) || null,
    tp2: Number(row.tp2) || null,
  };

  const price = h("b", { text: "…" });
  const change = h("span", { class: "chart-change", text: "" });
  const canvas = h("canvas", { class: "chart-canvas" });
  const foot = h("div", { class: "chart-foot" });
  const status = h("p", { class: "chart-status", text: "Candles load ho rahi hain…" });
  const close = h("button", {
    class: "chart-close", type: "button", "aria-label": "Close", text: "×",
    onclick: () => closeChart(),
  });
  const overlay = h("div", { class: "chart-modal" },
    h("div", { class: "chart-panel" },
      h("div", { class: "chart-head" },
        h("div", {},
          h("h2", { text: row.symbol }),
          h("p", { class: "sub", text: `${market} · ${interval} · ${row.status || "active"}` })
        ),
        h("span", { class: "live-dot", title: "live" }),
        close
      ),
      h("div", { class: "chart-price" }, price, change),
      canvas,
      foot,
      status
    )
  );
  overlay.addEventListener("click", (event) => {
    if (event.target === overlay) closeChart();
  });
  document.body.appendChild(overlay);
  document.body.style.overflow = "hidden";

  const onKey = (event) => {
    if (event.key === "Escape") closeChart();
  };
  const onResize = () => {
    if (state.chart.rows) drawChart(canvas, state.chart.rows, state.chart.levels);
  };
  window.addEventListener("keydown", onKey);
  window.addEventListener("resize", onResize);
  state.chart = { overlay, timer: null, key: onKey, resize: onResize,
                  rows: null, levels };

  const load = async () => {
    clearTimeout(state.chart.timer);
    try {
      const data = await state.api.candles({
        market, symbol: row.symbol, interval, limit: 160,
      });
      if (state.chart.overlay !== overlay) return;
      const rows = data.candles || [];
      if (!rows.length) throw new Error("koi candle nahi mili");
      const last = Number(data.last || rows[rows.length - 1][4]);
      const first = Number(rows[0][4]) || last;
      const diff = first ? ((last - first) / first) * 100 : 0;
      price.textContent = fmtAxis(last);
      change.textContent = `${diff >= 0 ? "+" : ""}${diff.toFixed(2)}% · ${rows.length} candles`;
      change.className = `chart-change ${diff >= 0 ? "up" : "down"}`;
      state.chart.rows = rows;
      drawChart(canvas, rows, levels);
      foot.replaceChildren(
        levelChip("Entry", levels.entry, "entry"),
        levelChip("SL", levels.sl, "stop"),
        levelChip("TP1", levels.tp1, "tp"),
        levelChip("TP2", levels.tp2, "tp")
      );
      status.textContent = `Live · ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })} · har 15s refresh · ${data.source || ""}`;
    } catch (error) {
      if (state.chart.overlay !== overlay) return;
      status.textContent = `Chart error: ${error.message}`;
    } finally {
      if (state.chart.overlay === overlay) {
        state.chart.timer = setTimeout(load, 15000);
      }
    }
  };
  load();
}

function closeChart() {
  const chart = state.chart;
  if (!chart || !chart.overlay) return;
  clearTimeout(chart.timer);
  window.removeEventListener("keydown", chart.key);
  window.removeEventListener("resize", chart.resize);
  chart.overlay.remove();
  document.body.style.overflow =
    els.modal && !els.modal.hidden ? "hidden" : "";
  state.chart = { overlay: null, timer: null, key: null, resize: null,
                  rows: null, levels: null };
}

function drawChart(canvas, rows, levels) {
  const dpr = window.devicePixelRatio || 1;
  const cssW = canvas.clientWidth || 340;
  const cssH = canvas.clientHeight || 360;
  canvas.width = Math.round(cssW * dpr);
  canvas.height = Math.round(cssH * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);

  const padL = 8;
  const padR = 66;
  const padT = 14;
  const padB = 22;
  const plotW = Math.max(40, cssW - padL - padR);
  const plotH = Math.max(60, cssH - padT - padB);
  const candles = rows.slice(-90);

  let hi = -Infinity;
  let lo = Infinity;
  for (const [, open, high, low, close] of candles) {
    hi = Math.max(hi, open, high, low, close);
    lo = Math.min(lo, open, high, low, close);
  }
  for (const value of Object.values(levels)) {
    if (Number.isFinite(value) && value > 0) {
      hi = Math.max(hi, value);
      lo = Math.min(lo, value);
    }
  }
  if (!Number.isFinite(hi) || !Number.isFinite(lo)) return;
  const margin = (hi - lo) * 0.06 || Math.abs(hi) * 0.01 || 1;
  hi += margin;
  lo -= margin;
  const yOf = (value) => padT + ((hi - value) / (hi - lo)) * plotH;
  const step = plotW / candles.length;

  ctx.font = "10px ui-monospace, SFMono-Regular, Menlo, monospace";
  ctx.textBaseline = "middle";
  for (let index = 0; index <= 3; index += 1) {
    const value = lo + ((hi - lo) * index) / 3;
    const y = yOf(value);
    ctx.strokeStyle = "rgba(95, 211, 255, 0.08)";
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(padL + plotW, y);
    ctx.stroke();
    ctx.fillStyle = "#6c8ba0";
    ctx.textAlign = "right";
    ctx.fillText(fmtAxis(value), cssW - 6, y);
  }

  candles.forEach(([, open, high, low, close], index) => {
    const x = padL + index * step + step / 2;
    const up = close >= open;
    ctx.strokeStyle = up ? "#35e0a1" : "#ff4d63";
    ctx.fillStyle = ctx.strokeStyle;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, yOf(high));
    ctx.lineTo(x, yOf(low));
    ctx.stroke();
    const bodyW = Math.max(1.5, step * 0.62);
    const bodyTop = yOf(Math.max(open, close));
    const bodyHeight = Math.max(1, Math.abs(yOf(open) - yOf(close)));
    ctx.fillRect(x - bodyW / 2, bodyTop, bodyW, bodyHeight);
  });

  const levelRows = [
    ["Entry", levels.entry, "#5fd3ff"],
    ["SL", levels.sl, "#ff4d63"],
    ["TP1", levels.tp1, "#35e0a1"],
    ["TP2", levels.tp2, "#35e0a1"],
  ];
  ctx.setLineDash([4, 4]);
  ctx.textAlign = "left";
  for (const [label, value, color] of levelRows) {
    if (!Number.isFinite(value) || value <= 0) continue;
    const y = yOf(value);
    if (y < padT || y > padT + plotH) continue;
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.7;
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(padL + plotW, y);
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.fillStyle = color;
    ctx.fillText(`${label} ${fmtAxis(value)}`, padL + 4, y - 7);
  }
  ctx.setLineDash([]);

  const last = candles[candles.length - 1][4];
  const lastY = yOf(last);
  ctx.strokeStyle = "rgba(215, 236, 248, 0.55)";
  ctx.beginPath();
  ctx.moveTo(padL, lastY);
  ctx.lineTo(padL + plotW, lastY);
  ctx.stroke();
  ctx.fillStyle = "#5fd3ff";
  ctx.fillRect(cssW - padR + 2, lastY - 8, padR - 6, 16);
  ctx.fillStyle = "#050b11";
  ctx.textAlign = "center";
  ctx.fillText(fmtAxis(last), cssW - padR + 2 + (padR - 6) / 2, lastY);

  ctx.fillStyle = "#6c8ba0";
  ctx.textAlign = "left";
  ctx.fillText(new Date(candles[0][0]).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), padL, cssH - 8);
  ctx.textAlign = "right";
  ctx.fillText(new Date(candles[candles.length - 1][0]).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), padL + plotW, cssH - 8);
}


async function changeStatus(row, status) {
  if (!row || status === row.status) return;
  try {
    const updated = await state.api.setStatus(row.id, status);
    const index = state.all.findIndex((item) => item.id === row.id);
    if (index >= 0) state.all[index] = { ...state.all[index], ...updated };
    state.selected = state.all[index] || row;
    fillSheet(state.selected);
    renderAll();
    if (updated.settled) {
      const pnl = Number(updated.settled.pnl || 0);
      const sign = pnl >= 0 ? "+" : "−";
      toast(`Position band ho gayi @ ${fmtPrice(updated.settled.exit)} · ${sign}$${Math.abs(pnl).toFixed(2)} P&L`);
      await loadTradeAccount();
    } else {
      toast(`Status: ${statusLabel(status)}`);
    }
  } catch (error) {
    toast(`Update nahi hui: ${error.message}`);
  }
}

async function copyPlan(row) {
  const text = planText(row);
  try {
    await navigator.clipboard.writeText(text);
    toast("Plan copy ho gaya");
  } catch {
    const area = h("textarea", { style: "position:fixed;opacity:0" });
    area.value = text;
    document.body.append(area);
    area.select();
    try { document.execCommand("copy"); toast("Plan copy ho gaya"); }
    catch { toast("Copy nahi ho saka"); }
    area.remove();
  }
}

/* Routing */

const ROUTES = ["signals", "history", "intel", "trades", "settings"];

function currentRoute() {
  const hash = window.location.hash.replace(/^#\/?/, "");
  return ROUTES.includes(hash) ? hash : "signals";
}

function applyRoute(route) {
  state.route = route;
  els.viewSignals.hidden = route !== "signals";
  els.viewHistory.hidden = route !== "history";
  els.viewIntel.hidden = route !== "intel";
  els.viewTrades.hidden = route !== "trades";
  els.viewSettings.hidden = route !== "settings";
  for (const tab of els.tabs) {
    tab.classList.toggle("active", tab.dataset.route === route);
  }
  if (route !== "signals") {
    state.newCount = 0;
    renderBadge();
  }
  if (route === "intel") loadIntel(false);
  if (route === "trades") {
    loadTradeAccount(true);
    loadAuto();
    startAutoPoll();
  } else {
    stopAutoPoll();
  }
  if (route === "settings") loadSettingsInfo();
  if (!els.modal.hidden) closeModal(true);
  window.scrollTo({ top: 0 });
}

function navigate(route) {
  if (window.location.hash === `#/${route}`) applyRoute(route);
  else window.location.hash = `#/${route}`;
}

/* Intel */

const INTEL_API = { news: "news", earnings: "analyst", congress: "pelosi" };

function intelRelTime(value) {
  if (!value) return "";
  try {
    return timeAgo(value);
  } catch {
    return value;
  }
}

async function loadIntel(force = false) {
  if (!state.api) return;
  const tab = state.intel.tab;
  if (state.intel.loading[tab]) return;
  if (!force && state.intel.data[tab]) {
    renderIntel();
    return;
  }
  state.intel.loading[tab] = true;
  state.intel.error[tab] = "";
  renderIntel();
  try {
    if (tab === "news") {
      state.intel.data.news = await state.api.news({ hours: 72, refresh: force });
    } else if (tab === "earnings") {
      state.intel.data.earnings = await state.api.analyst({ refresh: force });
    } else {
      state.intel.data.congress = await state.api.pelosi({ limit: 40, refresh: force });
    }
  } catch (error) {
    state.intel.error[tab] = error.message;
  } finally {
    state.intel.loading[tab] = false;
    if (state.route === "intel" && state.intel.tab === tab) renderIntel();
  }
}

function intelLink(url, label) {
  if (!url) return null;
  return h("a", { href: url, target: "_blank", rel: "noopener noreferrer", text: label });
}

function newsView(data) {
  const items = data.items || [];
  const moves = data.moves || [];
  const nodes = [];
  if (moves.length) {
    nodes.push(h("div", { class: "intel-moves" },
      moves.map((move) => h("span", {
        class: `move-chip ${Number(move.pct) >= 0 ? "up" : "down"}`,
        text: `${move.ticker} ${Number(move.pct).toFixed(2)}%`,
      }))
    ));
  }
  if (!items.length) {
    nodes.push(h("p", { class: "hint", text: "Is waqt koi fresh headline nahi mili. Refresh karein ya 72h window barhayein." }));
  }
  for (const item of items) {
    nodes.push(h("article", { class: "intel-item" },
      h("div", { class: "intel-head" },
        h("span", { class: "src", text: item.source || "news" }),
        h("span", { text: item.ticker || "" }),
        item.form ? h("span", { text: item.form }) : null,
        h("span", { class: "when", text: intelRelTime(item.time) })
      ),
      h("h3", { text: item.title || "(no title)" }),
      item.summary ? h("p", { text: item.summary.slice(0, 220) }) : null,
      intelLink(item.url, "Open story")
    ));
  }
  return nodes;
}

function earningsView(data) {
  const companies = data.companies || [];
  const nodes = [];
  if (!companies.length) {
    nodes.push(h("p", { class: "hint", text: "SEC facts nahi mile. US stock symbols (AAPL, NVDA) try karein." }));
  }
  for (const company of companies) {
    const changes = company.changes || [];
    const filings = company.filings || {};
    nodes.push(h("article", { class: "intel-item" },
      h("div", { class: "intel-head" },
        h("span", { class: "src", text: "SEC EDGAR" }),
        h("span", { text: company.ticker || "" })
      ),
      h("h3", { text: company.name || company.ticker || "" }),
      changes.length ? h("ul", { class: "change-list" },
        changes.slice(0, 8).map((line) => h("li", { text: line }))) : null,
      company.note ? h("p", { text: company.note }) : null,
      filings.report ? intelLink(filings.report.url, `${filings.report.form} · ${filings.report.filed}`) : null,
      filings.earnings_8k ? intelLink(filings.earnings_8k.url, `8-K · ${filings.earnings_8k.filed}`) : null
    ));
  }
  return nodes;
}

function congressView(data) {
  const filings = data.filings || [];
  const nodes = [];
  if (!filings.length) {
    nodes.push(h("p", { class: "hint", text: "Is saal koi PTR filing nahi mili." }));
  }
  for (const filing of filings) {
    nodes.push(h("article", { class: "intel-item" },
      h("div", { class: "intel-head" },
        h("span", { class: "src", text: filing.type_name || "PTR" }),
        h("span", { text: filing.filed || "" })
      ),
      h("h3", { text: filing.name || "Member" }),
      h("p", { text: [filing.district, filing.member_type].filter(Boolean).join(" · ") }),
      intelLink(filing.url, "Open filing")
    ));
  }
  return nodes;
}

function renderIntel() {
  const tab = state.intel.tab;
  const data = state.intel.data[tab];
  els.intelEmpty.hidden = true;
  if (state.intel.loading[tab]) {
    els.intelBody.replaceChildren(h("p", { class: "hint", text: "Intel load ho raha hai… (SEC/News slow ho sakta hai)" }));
    els.intelUpdated.textContent = "";
    return;
  }
  if (state.intel.error[tab]) {
    els.intelBody.replaceChildren(h("p", { class: "hint", text: `Intel error: ${state.intel.error[tab]}` }));
    els.intelUpdated.textContent = "";
    return;
  }
  if (!data) {
    els.intelBody.replaceChildren(h("p", { class: "hint", text: "Load karne ke liye tab kholen." }));
    return;
  }
  const nodes = tab === "news" ? newsView(data)
    : tab === "earnings" ? earningsView(data)
      : congressView(data);
  els.intelBody.replaceChildren(...nodes);
  els.intelEmpty.hidden = true;
  const when = data.generated_at ? new Date(data.generated_at) : null;
  els.intelUpdated.textContent = when && !Number.isNaN(when.getTime())
    ? `Updated ${when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}${data.cached ? " · cached" : ""}`
    : "";
}

function setIntelTab(tab) {
  if (!INTEL_API[tab]) return;
  state.intel.tab = tab;
  for (const chip of els.intelTabs.querySelectorAll(".chip")) {
    chip.classList.toggle("active", chip.dataset.intel === tab);
  }
  renderIntel();
  if (!state.intel.data[tab]) loadIntel(false);
}

/* Trades */

function statCell(label, value, tone = "", hero = false) {
  return h("div", { class: hero ? "stat hero" : "stat" },
    h("label", { text: label }),
    h("b", { class: tone, text: value })
  );
}

async function loadTradeAccount(force = false) {
  if (!state.api) return;
  if (state.trade.loading) return;
  state.trade.loading = true;
  renderTrades();
  try {
    state.trade.account = await state.api.tradeAccount("paper");
    if (!state.trade.status) state.trade.status = await state.api.tradeStatus();
    state.trade.error = "";
  } catch (error) {
    state.trade.error = error.message;
  } finally {
    state.trade.loading = false;
    if (state.route === "trades") renderTrades();
    renderSettingsTrading();
  }
}

async function loadTradeStatus() {
  try {
    state.trade.status = await state.api.tradeStatus();
  } catch {
    /* settings panel shows the failure */
  }
  renderSettingsTrading();
}

function renderTrades() {
  const account = state.trade.account;
  if (!account) {
    els.tradeStats.replaceChildren();
    els.tradePositions.replaceChildren();
    els.tradeOrders.replaceChildren();
    els.tradePositionsEmpty.hidden = false;
    els.tradeOrdersEmpty.hidden = false;
    els.tradeMode.textContent = state.trade.error
      ? `Trade data nahi mila: ${state.trade.error}`
      : "Paper account load ho raha hai…";
    return;
  }
  const pnlTone = account.pnl > 0 ? "up" : account.pnl < 0 ? "down" : "";
  const closed = (account.orders || []).filter(
    (order) => order.side === "sell" && order.pnl !== null && order.pnl !== undefined);
  const realized = closed.reduce((sum, order) => sum + Number(order.pnl || 0), 0);
  const wins = closed.filter((order) => Number(order.pnl) > 0).length;
  const winRate = closed.length ? Math.round((wins / closed.length) * 100) : 0;
  els.tradeStats.replaceChildren(
    statCell("Paper equity", `$${Number(account.equity).toFixed(2)}`, pnlTone, true),
    statCell("P&L", `${account.pnl >= 0 ? "+" : "−"}$${Math.abs(Number(account.pnl)).toFixed(2)}`, pnlTone),
    statCell("Realized", `${realized >= 0 ? "+" : "−"}$${Math.abs(realized).toFixed(2)}`,
      realized > 0 ? "up" : realized < 0 ? "down" : ""),
    statCell("Win rate", closed.length ? `${winRate}%` : "—"),
    statCell("Trades", String(closed.length)),
    statCell("Open value", `$${Number(account.position_value).toFixed(2)}`),
    statCell("Cash", `$${Number(account.cash).toFixed(2)}`)
  );

  const positions = account.positions || [];
  els.tradePositions.replaceChildren(...positions.map((position) => {
    const pnl = Number(position.unrealized) || 0;
    const avg = Number(position.avg_price) || 0;
    const last = Number(position.last || avg) || avg;
    const pct = avg > 0 ? ((last - avg) / avg) * 100 : 0;
    const chart = h("button", { type: "button", text: "Chart" });
    chart.addEventListener("click", () => openChart(position));
    const sell = h("button", { type: "button", text: "Sell" });
    sell.addEventListener("click", () => sellPosition(position, sell));
    return h("div", { class: "pos-row" },
      h("div", { class: "pos-head" },
        h("span", { class: "sym", text: position.symbol }),
        h("span", { class: `pnl ${pnl >= 0 ? "up" : "down"}`, text: `${pnl >= 0 ? "+" : "−"}$${Math.abs(pnl).toFixed(2)}` })
      ),
      h("div", { class: "pos-foot" },
        h("span", { class: "meta" },
          h("span", { text: `${fmtQty(position.qty)} ${String(position.symbol).replace(/USDT$/, "").replace(/USD$/, "")}` }),
          h("span", { text: `${fmtPrice(avg)} → ${fmtPrice(last)} (${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%)` })
        ),
        h("div", { class: "pos-actions" }, chart, sell)
      )
    );
  }));
  els.tradePositionsEmpty.hidden = positions.length > 0;

  const orders = account.orders || [];
  els.tradeOrders.replaceChildren(...orders.map((order) => h("div", { class: "order-row" },
    h("span", { class: `side ${order.side === "sell" ? "sell" : ""}`, text: order.side }),
    h("span", { class: "sym", text: order.symbol }),
    h("span", { class: "meta" },
      h("span", { text: `${fmtQty(order.qty)} @ ${fmtPrice(order.price)}` }),
      h("span", { text: order.mode || "paper" })
    ),
    order.pnl !== null && order.pnl !== undefined
      ? h("span", { class: `pnl ${order.pnl >= 0 ? "up" : "down"}`, text: `${order.pnl >= 0 ? "+" : "−"}$${Math.abs(Number(order.pnl)).toFixed(2)}` })
      : null,
    h("span", { class: "when", text: intelRelTime(order.created_at) })
  )));
  els.tradeOrdersEmpty.hidden = orders.length > 0;

  const status = state.trade.status;
  if (!status) {
    els.tradeMode.textContent = "Trading status load ho raha hai…";
  } else {
    els.tradeMode.textContent = status.live_enabled
      ? `Live trading ENABLED (${(status.live_brokers || []).join(", ")}) — orders real money ja sakte hain. Binance keys: set.`
      : `Paper mode. Binance keys: ${status.binance_configured ? "set" : "not set"} · Testnet: ${status.binance_testnet_configured ? "ready" : "not set"} · Live: locked.`;
  }
}

function sellPosition(position, button) {
  if (!position.signal_id) {
    toast("Is position ka signal id nahi mila");
    return;
  }
  const key = `pos:${position.symbol}:${position.qty}`;
  if (state.trade.pending === key) {
    clearTimeout(state.trade.pendingTimer);
    state.trade.pending = null;
    button.classList.remove("confirming");
    button.disabled = true;
    state.api.tradeOrder({
      signalId: position.signal_id,
      qty: position.qty,
      side: "sell",
      confirm: "PAPER",
    }).then((order) => {
      toast(`Sell filled · ${fmtQty(order.qty)} ${order.symbol}`);
      return loadTradeAccount(true);
    }).catch((error) => {
      toast(`Sell nahi hua: ${error.message}`);
      button.disabled = false;
    });
    return;
  }
  state.trade.pending = key;
  button.textContent = "Confirm?";
  button.classList.add("confirming");
  clearTimeout(state.trade.pendingTimer);
  state.trade.pendingTimer = setTimeout(() => {
    state.trade.pending = null;
    button.textContent = "Sell";
    button.classList.remove("confirming");
  }, 5000);
}

/* Settings info */

async function loadSettingsInfo() {
  if (!state.api) return;
  if (!state.trade.status) await loadTradeStatus();
  if (!state.trade.skills) {
    try {
      state.trade.skills = await state.api.skills();
    } catch {
      state.trade.skills = null;
    }
  }
  renderSettingsTrading();
  loadPaperBackups();
}

function renderSettingsTrading() {
  const status = state.trade.status;
  const skills = state.trade.skills;
  if (!status) {
    els.tradingInfo.replaceChildren(h("p", { class: "hint", text: "Trading status load nahi hua." }));
    return;
  }
  const rules = status.rules || {};
  const paper = status.paper || {};
  const installed = skills ? skills.skills.filter((item) => item.installed).length : "…";
  els.tradingInfo.replaceChildren(
    h("div", { class: "info-row" }, h("span", { text: "Paper equity" }),
      h("b", { text: `$${Number(paper.equity || 0).toFixed(2)}` })),
    h("div", { class: "info-row" }, h("span", { text: "Budget" }),
      h("b", { text: `$${Number(rules.budget || 0).toFixed(2)}` })),
    h("div", { class: "info-row" }, h("span", { text: "Max loss / trade" }),
      h("b", { text: `$${Number(rules.max_loss_per_trade_usd || 0).toFixed(2)}` })),
    h("div", { class: "info-row" }, h("span", { text: "Binance keys" }),
      h("b", { class: status.binance_configured ? "good" : "warn", text: status.binance_configured ? "connected" : "not set" })),
    h("div", { class: "info-row" }, h("span", { text: "Binance testnet" }),
      h("b", { class: status.binance_testnet_configured ? "good" : "warn", text: status.binance_testnet_configured ? "ready" : "not set" })),
    h("div", { class: "info-row" }, h("span", { text: "Live trading" }),
      h("b", { class: status.live_enabled ? "bad" : "good", text: status.live_enabled ? `ENABLED (${(status.live_brokers || []).join(", ")})` : "locked" })),
    h("div", { class: "info-row" }, h("span", { text: "Trader skills" }),
      h("b", { text: `${installed}/11 installed` }))
  );
}

/* Settings */

function fillSettingsForm() {
  els.setBase.value = state.settings.baseUrl;
  els.setKey.value = state.settings.apiKey;
  els.setInterval.value = String(state.settings.refreshSeconds);
}

async function testConnection() {
  els.testBtn.disabled = true;
  els.settingsMsg.textContent = "Testing…";
  const api = new Api({ baseUrl: els.setBase.value, apiKey: els.setKey.value });
  try {
    await api.health();
    const data = await api.signals({ limit: 1 });
    els.settingsMsg.textContent = `Connected · ${data.count} signal(s) visible`;
  } catch (error) {
    els.settingsMsg.textContent = `Failed: ${error.message}`;
  } finally {
    els.testBtn.disabled = false;
  }
}

function reloadServerData() {
  state.intel.data = { news: null, earnings: null, congress: null };
  state.intel.error = { news: "", earnings: "", congress: "" };
  state.intel.loading = { news: false, earnings: false, congress: false };
  state.trade.status = null;
  state.trade.account = null;
  state.trade.skills = null;
  state.universe = null;
  renderUniverse();
  loadUniverse();
  loadTradeStatus();
  loadTradeAccount(true);
}

async function autoConnect() {
  if (!isNative() || state.settings.configured) return;
  els.settingsMsg.textContent = "Server se connect kar rahe hain…";
  const api = new Api({ baseUrl: els.setBase.value, apiKey: els.setKey.value });
  try {
    await api.health();
    const data = await api.signals({ limit: 1 });
    state.settings = saveSettings({
      baseUrl: els.setBase.value.trim(),
      apiKey: els.setKey.value,
      refreshSeconds: Number(els.setInterval.value),
      configured: true,
    });
    state.api = new Api(state.settings);
    els.settingsMsg.textContent = `Connected · ${data.count} signal(s)`;
    renderSetupBanner();
    reloadServerData();
    schedulePoll();
    refresh(true);
    setTimeout(() => navigate("signals"), 900);
  } catch (error) {
    els.settingsMsg.textContent = `Connect nahi hua: ${error.message}. URL aur API key check karein.`;
  }
}

function saveForm(event) {
  event.preventDefault();
  const baseUrl = els.setBase.value.trim();
  const urls = baseUrl.split(",").map((item) => item.trim()).filter(Boolean);
  if (!urls.length) {
    els.settingsMsg.textContent = "Kam az kam ek server URL likhein";
    return;
  }
  const bad = urls.find((item) => {
    try {
      return !/^https?:$/.test(new URL(item).protocol);
    } catch {
      return true;
    }
  });
  if (bad) {
    els.settingsMsg.textContent = `URL galat hai: ${bad} (http:// se shuru honi chahiye)`;
    return;
  }
  state.settings = saveSettings({
    baseUrl,
    apiKey: els.setKey.value,
    refreshSeconds: Number(els.setInterval.value),
    configured: true,
  });
  state.api = new Api(state.settings);
  els.settingsMsg.textContent = "Saved. Connecting…";
  renderSetupBanner();
  reloadServerData();
  schedulePoll();
  refresh(true);
  toast("Settings save ho gayin");
}

async function enableNotifications() {
  if (!("Notification" in window)) {
    toast("Is device par notifications support nahi hain");
    return;
  }
  try {
    const permission = await Notification.requestPermission();
    toast(permission === "granted" ? "Notifications on" : "Permission nahi mili");
  } catch {
    toast("Notifications enable nahi ho sakin");
  }
}

/* Polling */

function schedulePoll() {
  clearInterval(state.pollTimer);
  const seconds = Math.max(15, Number(state.settings.refreshSeconds) || 60);
  state.pollTimer = setInterval(() => {
    if (!document.hidden) refresh(false);
  }, seconds * 1000);
}

/* Service worker */

function registerServiceWorker() {
  if (!("serviceWorker" in navigator) || isNative()) return;
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("sw.js").catch(() => {});
  });
}

/* Events */

function setScanUi(running) {
  state.scanning = running;
  els.scanBtn.disabled = running;
  els.scanBtn.classList.toggle("spinning", running);
  if (!running) els.scanProgress.hidden = true;
}

function showScanProgress(done, total, symbol) {
  els.scanProgress.hidden = false;
  const percent = total > 0 ? Math.max(4, Math.min(100, Math.round((done / total) * 100))) : 4;
  els.scanFill.style.width = `${percent}%`;
  els.scanText.textContent = total > 0
    ? `Scan ${done}/${total}${symbol ? ` · ${symbol}` : ""}`
    : "Coins list load ho rahi hai…";
}

function pollScan() {
  clearTimeout(state.scanTimer);
  let misses = 0;
  const tick = async () => {
    let status = null;
    try {
      status = await state.api.scanStatus();
      misses = 0;
    } catch (error) {
      misses += 1;
      if (misses >= 4) {
        setScanUi(false);
        toast(`Scan status nahi mila: ${error.message}`);
        return;
      }
      state.scanTimer = setTimeout(tick, 2000);
      return;
    }

    if (status.state === "running") {
      showScanProgress(Number(status.done) || 0, Number(status.total) || 0, status.symbol);
      state.scanTimer = setTimeout(tick, 900);
      return;
    }

    setScanUi(false);
    if (status.state === "error") {
      toast(`Scan fail: ${status.message || "unknown error"}`);
      return;
    }
    if (status.state === "done") {
      els.scanProgress.hidden = false;
      els.scanFill.style.width = "100%";
      els.scanText.textContent = `Scan complete · ${status.count || 0} signals · ${status.elapsed_seconds || 0}s`;
      state.scanTimer = setTimeout(() => { els.scanProgress.hidden = true; }, 2000);
      toast(`${status.count || 0} signal mile · ${status.new || 0} naye`);
      await refresh(false);
      loadUniverse();
    }
  };
  tick();
}

async function scanNow() {
  if (state.scanning) return;
  setScanUi(true);
  showScanProgress(0, 0, "");
  toast("Sab markets scan ho rahe hain…");
  try {
    await state.api.scanStart();
    pollScan();
  } catch (error) {
    setScanUi(false);
    toast(`Scan start nahi hua: ${error.message}`);
  }
}

async function resumeScan() {
  try {
    const status = await state.api.scanStatus();
    if (status && status.state === "running") {
      setScanUi(true);
      pollScan();
    }
  } catch {
    /* server not reachable yet */
  }
}

async function resetPaperAccount() {
  try {
    const result = await state.api.resetPaper();
    toast(result.backup
      ? "Paper account reset — backup save ho gaya"
      : "Paper account reset ho gaya");
    await loadTradeAccount(true);
    renderSettingsTrading();
    await loadPaperBackups();
  } catch (error) {
    toast(`Reset nahi hua: ${error.message}`);
  }
}

async function loadPaperBackups() {
  if (!state.api) return [];
  try {
    const data = await state.api.paperBackups();
    const items = data.backups || [];
    els.paperBackupNote.textContent = items.length
      ? `${items.length} backup(s) · latest ${items[0].modified.replace("T", " ").replace("Z", " UTC")}`
      : "Abhi koi backup nahi — reset karne par pehle backup banta hai.";
    return items;
  } catch {
    els.paperBackupNote.textContent = "Backups load nahi hue.";
    return [];
  }
}

function bindPaperReset() {
  const sync = () => {
    const word = els.paperResetWord.value.trim().toUpperCase();
    els.paperReset.disabled = word !== "RESET";
    els.paperRestore.disabled = word !== "RESTORE";
  };
  els.paperResetWord.addEventListener("input", sync);
  els.paperReset.addEventListener("click", () => {
    if (els.paperResetWord.value.trim().toUpperCase() !== "RESET") return;
    els.paperResetWord.value = "";
    sync();
    resetPaperAccount();
  });
  els.paperRestore.addEventListener("click", () => {
    if (els.paperResetWord.value.trim().toUpperCase() !== "RESTORE") return;
    els.paperResetWord.value = "";
    sync();
    restorePaperAccount();
  });
  sync();
}

async function restorePaperAccount() {
  try {
    const result = await state.api.restorePaper();
    toast(`Backup restore ho gaya (${result.modified})`);
    await loadTradeAccount(true);
    renderSettingsTrading();
    await loadPaperBackups();
  } catch (error) {
    toast(`Restore nahi hua: ${error.message}`);
  }
}

/* Auto demo */

function autoDuration(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours && minutes) return `${hours}h ${minutes}m`;
  if (hours) return `${hours}h`;
  return `${minutes}m`;
}

async function loadAuto() {
  if (!state.api) return;
  if (state.auto.loading) return;
  state.auto.loading = true;
  try {
    state.auto.status = await state.api.autoStatus();
    state.auto.error = "";
  } catch (error) {
    state.auto.error = error.message;
  } finally {
    state.auto.loading = false;
    if (state.route === "trades") renderAuto();
  }
}

function startAutoPoll() {
  stopAutoPoll();
  state.auto.timer = setInterval(() => {
    if (state.route === "trades") loadAuto();
  }, 20000);
}

function stopAutoPoll() {
  if (state.auto.timer) {
    clearInterval(state.auto.timer);
    state.auto.timer = null;
  }
}

function renderAuto() {
  const status = state.auto.status;
  if (!status) {
    els.autoMode.textContent = state.auto.error
      ? `Auto status nahi mila: ${state.auto.error}`
      : "Auto status load ho raha hai…";
    return;
  }
  const limits = status.limits || {};
  const paused = Number(status.paused_until || 0) * 1000 > Date.now();
  if (!status.enabled) {
    els.autoMode.textContent = "Auto demo config mein band hai (trading.auto.enabled).";
  } else if (status.armed) {
    els.autoMode.textContent = `PAPER auto ARMED — ${autoDuration(status.seconds_left)} baqi. Sirf crypto signals, fake cash, real prices.`;
  } else {
    els.autoMode.textContent = "Paper auto idle — arm karne ke liye ARM PAPER type karein. Live trading locked hai.";
  }

  const dayPnl = Number(status.day_pnl || 0);
  const tone = dayPnl > 0 ? "up" : dayPnl < 0 ? "down" : "";
  els.autoStats.replaceChildren(
    statCell("Auto P&L (aaj)", `${dayPnl >= 0 ? "+" : "−"}$${Math.abs(dayPnl).toFixed(2)}`, tone, true),
    statCell("Trades aaj", String(status.day_trades || 0)),
    statCell("Open", String((status.open || []).length)),
    statCell("Lagatar loss", String(status.consecutive_losses || 0)),
    statCell("Mode", String(status.mode || "paper").toUpperCase()),
    statCell("State", paused ? "cooldown" : status.armed ? "armed" : "idle",
      paused ? "down" : status.armed ? "up" : "")
  );

  const opens = status.open || [];
  els.autoOpen.replaceChildren(...opens.map((item) => h("div", { class: "pos-row" },
    h("div", { class: "pos-head" },
      h("span", { class: "sym", text: item.symbol }),
      h("span", { class: "meta", text: `${fmtQty(item.qty)} @ ${fmtPrice(item.entry)}` })
    ),
    h("div", { class: "pos-foot" },
      h("span", { class: "meta" },
        h("span", { text: `SL ${fmtPrice(item.sl)}` }),
        h("span", { text: `TP ${fmtPrice(item.tp)}` })
      ),
      h("span", { class: "when", text: intelRelTime(item.opened_at) })
    )
  )));
  if (!opens.length) {
    els.autoOpen.replaceChildren(h("p", { class: "hint", text: "Koi auto position khuli nahi." }));
  }

  const fee = Number(limits.fee_bps || 0);
  const slip = Number(limits.slippage_bps || 0);
  els.autoNote.textContent = [
    `Max ${limits.max_open_positions || 0} open · ${limits.max_trades_per_day || 0} trades/day`,
    `risk $${Number(limits.risk_per_trade_usd || 0).toFixed(2)}/trade`,
    `daily loss limit $${Number(limits.daily_loss_limit_usd || 0).toFixed(2)}`,
    `${fee} bps fee + ${slip} bps slippage`,
  ].join(" · ") + (paused
    ? ` · cooldown ${autoDuration(Number(status.paused_until) - Date.now() / 1000)}`
    : "");

  const events = status.events || [];
  els.autoEvents.replaceChildren(...events.map((event) => h("div", { class: "order-row" },
    h("span", { class: `side ${event.level === "error" || event.level === "warn" ? "sell" : ""}`, text: event.action }),
    h("span", { class: "sym", text: event.symbol || event.stage }),
    h("span", { class: "meta", text: event.reason || "" }),
    h("span", { class: "when", text: intelRelTime(event.ts) })
  )));
  if (!events.length) {
    els.autoEvents.replaceChildren(h("p", { class: "hint", text: "Auto log abhi khali hai." }));
  }
  bindAutoReady();
}

function bindAutoReady() {
  const status = state.auto.status;
  const word = els.autoWord.value.trim().toUpperCase();
  els.autoArm.disabled = !status || !status.enabled || word !== "ARM PAPER";
  els.autoDisarm.disabled = !status || word !== "DISARM";
  els.autoFlatten.disabled = !status || word !== "FLATTEN";
}

async function autoAction(action) {
  const word = els.autoWord.value.trim().toUpperCase();
  els.autoWord.value = "";
  bindAutoReady();
  try {
    if (action === "arm") {
      const status = await state.api.autoArm({ confirm: word, mode: "paper", minutes: 1440 });
      state.auto.status = status;
      toast("Auto paper demo arm ho gaya");
    } else if (action === "disarm") {
      state.auto.status = await state.api.autoDisarm();
      toast("Auto demo disarm ho gaya");
    } else {
      const result = await state.api.autoFlatten();
      toast(`${result.count || 0} auto position(s) band ho gayi`);
    }
    await loadAuto();
    await loadTradeAccount(true);
  } catch (error) {
    toast(`Auto ${action} nahi hua: ${error.message}`);
    await loadAuto();
  }
}

function bindAuto() {
  els.autoWord.addEventListener("input", bindAutoReady);
  els.autoArm.addEventListener("click", () => autoAction("arm"));
  els.autoDisarm.addEventListener("click", () => autoAction("disarm"));
  els.autoFlatten.addEventListener("click", () => autoAction("flatten"));
  bindAutoReady();
}

function bind() {
  els.refresh.addEventListener("click", () => refresh(true));
  els.scanBtn.addEventListener("click", scanNow);
  els.errorRetry.addEventListener("click", () => refresh(true));
  els.setupBtn.addEventListener("click", () => navigate("settings"));

  els.marketFilter.addEventListener("click", (event) => {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    state.market = chip.dataset.market;
    for (const item of els.marketFilter.querySelectorAll(".chip")) {
      item.classList.toggle("active", item === chip);
    }
    renderSignals();
  });

  els.search.addEventListener("input", () => {
    state.query = els.search.value;
    renderSignals();
  });

  els.newBanner.addEventListener("click", () => {
    state.newCount = 0;
    renderBadge();
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  for (const tab of els.tabs) {
    tab.addEventListener("click", () => navigate(tab.dataset.route));
  }

  els.historyStatus.addEventListener("change", () => {
    state.historyStatus = els.historyStatus.value;
    renderHistory();
  });

  els.form.addEventListener("submit", saveForm);
  els.testBtn.addEventListener("click", testConnection);
  els.enableNotify.addEventListener("click", enableNotifications);

  els.intelTabs.addEventListener("click", (event) => {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    setIntelTab(chip.dataset.intel);
  });

  els.intelRefresh.addEventListener("click", () => {
    state.intel.data[state.intel.tab] = null;
    loadIntel(true);
    toast("Intel refresh ho raha hai…");
  });

  bindPaperReset();
  bindAuto();

  els.modal.addEventListener("click", (event) => {
    if (event.target === els.modal) closeModal();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeModal();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh(false);
  });

  window.addEventListener("hashchange", () => applyRoute(currentRoute()));
  window.addEventListener("popstate", () => {
    if (!els.modal.hidden) closeModal(true);
  });
}

/* Init */

function init() {
  state.api = new Api(state.settings);
  if (els.appVersion) els.appVersion.textContent = `v${APP_VERSION}`;
  fillSettingsForm();
  bind();
  if (!window.location.hash) history.replaceState(null, "", "#/signals");
  applyRoute(currentRoute());
  if (isNative() && !state.settings.configured) {
    navigate("settings");
    autoConnect();
  }
  registerServiceWorker();
  refresh(false);
  schedulePoll();
  loadUniverse();
  loadTradeStatus();
  resumeScan();
}

init();

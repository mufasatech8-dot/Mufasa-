// HUD decorations: clock, server label, decorative market-network canvas.
const MAP_LABELS = [
  { text: "BTC", x: 0.5, y: 0.24 },
  { text: "ETH", x: 0.13, y: 0.3 },
  { text: "SOL", x: 0.44, y: 0.42 },
  { text: "XRP", x: 0.24, y: 0.16 },
  { text: "BNB", x: 0.62, y: 0.52 },
  { text: "DOGE", x: 0.55, y: 0.76 },
  { text: "ADA", x: 0.78, y: 0.44 },
  { text: "LINK", x: 0.84, y: 0.66 },
];

function pad(n) {
  return String(n).padStart(2, "0");
}

function startClock() {
  const el = document.getElementById("hud-clock");
  if (!el) return;
  const tick = () => {
    const now = new Date();
    el.textContent = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
  };
  tick();
  setInterval(tick, 1000);
}

function startHost() {
  const el = document.getElementById("hud-host");
  if (!el) return;
  const show = () => {
    try {
      const saved = JSON.parse(localStorage.getItem("mufasa-settings-v1") || "{}");
      const first = String(saved.baseUrl || "").split(",")[0].trim();
      if (!first) {
        el.textContent = "local";
        return;
      }
      const url = new URL(first.includes("://") ? first : `http://${first}`);
      const hostname = url.hostname;
      if (hostname === "127.0.0.1" || hostname === "localhost" || hostname === "::1") {
        el.textContent = "local";
        return;
      }
      el.textContent = url.port ? `${hostname}:${url.port}` : hostname;
    } catch {
      el.textContent = "local";
    }
  };
  show();
  setInterval(show, 15000);
}

// Deterministic PRNG so the constellation does not jump between redraws.
function rng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function buildNodes(count) {
  const rand = rng(20261112);
  const nodes = [];
  for (let i = 0; i < count; i += 1) {
    const cluster = i % 3;
    const cx = cluster === 0 ? 0.32 : cluster === 1 ? 0.72 : 0.52;
    const cy = cluster === 0 ? 0.42 : cluster === 1 ? 0.55 : 0.78;
    const radius = cluster === 2 ? 0.16 : 0.2;
    const angle = rand() * Math.PI * 2;
    const dist = Math.sqrt(rand()) * radius;
    nodes.push({
      x: Math.min(0.94, Math.max(0.06, cx + Math.cos(angle) * dist * 1.5)),
      y: Math.min(0.9, Math.max(0.1, cy + Math.sin(angle) * dist)),
      r: 0.6 + rand() * 1.9,
      hot: rand() > 0.62,
      phase: rand() * Math.PI * 2,
    });
  }
  return nodes;
}

function startMap() {
  const canvas = document.getElementById("hud-canvas");
  if (!canvas) return;
  const host = canvas.parentElement;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const nodes = buildNodes(64);
  let width = 0;
  let height = 0;
  let start = 0;

  const resize = () => {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    width = host.clientWidth;
    height = host.clientHeight;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    start = performance.now();
  };

  const draw = (now) => {
    const t = (now - start) / 1000;
    if (!width || !height) return;
    ctx.clearRect(0, 0, width, height);

    // links
    ctx.lineWidth = 0.6;
    for (let i = 0; i < nodes.length; i += 1) {
      for (let j = i + 1; j < nodes.length; j += 1) {
        const a = nodes[i];
        const b = nodes[j];
        const dx = (a.x - b.x) * width;
        const dy = (a.y - b.y) * height;
        const dist = Math.hypot(dx, dy);
        if (dist > 58) continue;
        const alpha = (1 - dist / 58) * 0.22;
        ctx.strokeStyle = a.hot && b.hot
          ? `rgba(255, 120, 120, ${alpha * 1.5})`
          : `rgba(95, 211, 255, ${alpha})`;
        ctx.beginPath();
        ctx.moveTo(a.x * width, a.y * height);
        ctx.lineTo(b.x * width, b.y * height);
        ctx.stroke();
      }
    }

    // nodes
    nodes.forEach((n) => {
      const pulse = 0.6 + 0.4 * Math.sin(t * 1.4 + n.phase);
      const x = n.x * width;
      const y = n.y * height;
      const color = n.hot ? "rgba(255, 96, 112," : "rgba(95, 211, 255,";
      ctx.beginPath();
      ctx.arc(x, y, n.r, 0, Math.PI * 2);
      ctx.fillStyle = `${color}${(0.45 + 0.4 * pulse).toFixed(3)})`;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(x, y, n.r * 3.2, 0, Math.PI * 2);
      ctx.fillStyle = `${color}${(0.05 + 0.05 * pulse).toFixed(3)})`;
      ctx.fill();
    });

    ctx.font = "7px 'SF Mono', ui-monospace, monospace";
    ctx.fillStyle = "rgba(159, 196, 216, 0.65)";
    MAP_LABELS.forEach((label) => {
      ctx.fillText(label.text, label.x * width, label.y * height);
    });

  };

  // The Signals view is hidden by the `hidden` attribute on the section, so the
  // canvas drops out of layout and we stop burning frames until it returns.
  const isLive = () => host.isConnected && host.offsetParent !== null && !document.hidden;

  let raf = 0;
  let running = false;
  let last = 0;

  const loop = (now) => {
    if (!isLive()) {
      running = false;
      return;
    }
    if (now - last < 66) {
      raf = requestAnimationFrame(loop);
      return;
    }
    last = now;
    draw(now);
    raf = requestAnimationFrame(loop);
  };

  const ensure = () => {
    if (running || !isLive()) return;
    if (!width || !height) resize();
    running = true;
    start = performance.now();
    last = 0;
    raf = requestAnimationFrame(loop);
  };

  resize();
  window.addEventListener("resize", resize);
  document.addEventListener("visibilitychange", ensure);
  setInterval(ensure, 1500);
  ensure();
}

startClock();
startHost();
startMap();

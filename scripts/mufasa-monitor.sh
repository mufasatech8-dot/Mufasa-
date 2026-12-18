#!/bin/zsh
# Raat-bhar health monitor — har 10 minute LaunchAgent se chalta hai.
# logs/monitor.log mein ek line likhta hai; koi service down ho to ALERT.

ROOT=/Users/abc/Documents/Qoder/2026-11-05/7e71aa20
LOG="$ROOT/logs/monitor.log"
TS=$(date "+%Y-%m-%d %H:%M:%S")
STATUS=OK

check() { pgrep -f "$1" >/dev/null 2>&1 && echo ok || { echo DOWN; STATUS=ALERT; }; }

BOT=$(check "signal_engine bot")
SRV=$(check "signal_engine serve --host 0.0.0.0")
UI=$(check "serve_web.py 8788")
CAF=$(check "caffeinate -dimsu")

API=$(curl -s -m 5 -o /dev/null -w "%{http_code}" http://127.0.0.1:8765/health 2>/dev/null)
[ "$API" = "200" ] || STATUS=ALERT

KEY=""
[ -f "$HOME/.mufasa/api.env" ] && KEY=$(grep -o 'SIGNAL_API_KEY=.*' "$HOME/.mufasa/api.env" | cut -d= -f2 | tr -d '"'"'"'[:space:]')
ARGS=()
[ -n "$KEY" ] && ARGS=(-H "X-API-Key: $KEY")
AUTO=$(curl -s -m 5 "${ARGS[@]}" http://127.0.0.1:8765/trade/auto 2>/dev/null \
  | python3 -c "import json,sys
try:
    d=json.load(sys.stdin)
    print('armed=%s trades=%s pnl=%+.2f losses=%s open=%d' % (d['armed'], d['day_trades'], d['day_pnl'], d['consecutive_losses'], len(d['open'])))
except Exception:
    print('auto=?')" 2>/dev/null || echo "auto=?")

BATT=$(pmset -g batt 2>/dev/null | sed -n '2p' | sed 's/.*[[:space:]]\([0-9]*%\).*/\1/' | tr -d ' ')
CHG=$(pmset -g batt 2>/dev/null | sed -n '2p' | grep -q "AC attached; charging" && echo charging || { pmset -g batt 2>/dev/null | sed -n '2p' | grep -q "AC attached" && echo not-charging || echo battery; })

echo "$TS | $STATUS | bot=$BOT serve=$SRV ui=$UI caf=$CAF api=$API | lid=$(pmset -g | grep -q 'SleepDisabled.*1' && echo awake || echo sleep) | batt=$BATT/$CHG | $AUTO" >> "$LOG"

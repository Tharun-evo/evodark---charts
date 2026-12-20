#!/bin/zsh
# Start MetaTrader 5 (macOS Wine build) with the MWS_Feed expert attached automatically, so MWS Charts gets real
# broker prices for XAUUSD, XAGUSD and every forex pair. No clicks needed after the first MT5 login.
#
#   scripts/start_mt5_feed.sh             start MT5 with the feed (does nothing if the feed is already live)
#   scripts/start_mt5_feed.sh --restart   close a running MT5 gracefully first (it cannot pick up a startup config
#                                         while it is open)
#   scripts/start_mt5_feed.sh --status    only report whether the feed is live
#
# Env overrides: MT5_APP (default /Applications/MetaTrader 5.app), MT5_PREFIX (Wine prefix), MT5_SYMBOL (chart the
# EA sits on, default XAUUSD; use e.g. XAUUSDm if your broker only has suffixed names).
#
# Safety: MWS_Feed only writes files (no OrderSend/CTrade in its source). The startup config also switches
# "Algo Trading" OFF for this session (AllowLiveTrading=0), so no expert on any chart can trade until you press the
# Algo Trading button yourself. MT5 must already be logged in once (it reuses the saved login; this script never
# enters a password).
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
APP="${MT5_APP:-/Applications/MetaTrader 5.app}"
WINE="$APP/Contents/SharedSupport/wine/bin/wine"
export WINEPREFIX="${MT5_PREFIX:-$HOME/Library/Application Support/net.metaquotes.wine.metatrader5}"
export WINEDEBUG=-all
MTDIR="$WINEPREFIX/drive_c/Program Files/MetaTrader 5"
WIN_MT='C:\Program Files\MetaTrader 5'
SYMBOL="${MT5_SYMBOL:-XAUUSD}"
TICKS="$MTDIR/MQL5/Files/mws/ticks.json"

feed_age() {   # seconds since the EA last wrote ticks while connected to the broker (999999 = not live)
  [[ -f "$TICKS" ]] && grep -q '"connected":true' "$TICKS" && echo $(( $(date +%s) - $(stat -f %m "$TICKS") )) || echo 999999; }
mt5_running() { pgrep -f "terminal64.exe" >/dev/null 2>&1; }

if [[ ! -x "$WINE" || ! -f "$MTDIR/terminal64.exe" ]]; then
  echo "MetaTrader 5 not found (looked for $WINE and $MTDIR/terminal64.exe)."
  echo "Install MetaTrader 5 for Mac from metatrader5.com, open it once and log in, then run this again."
  exit 1
fi

if [[ "${1:-}" == "--status" ]]; then
  a=$(feed_age); if (( a < 5 )); then echo "MT5 feed live (ticks.json ${a}s old)"; else echo "MT5 feed not live"; fi
  mt5_running && echo "terminal64.exe is running" || echo "terminal64.exe is not running"
  exit 0
fi

if (( $(feed_age) < 5 )); then echo "MT5 feed already live: nothing to do."; exit 0; fi

if mt5_running; then
  if [[ "${1:-}" != "--restart" ]]; then
    echo "MetaTrader 5 is open but MWS_Feed is not running in it."
    echo "Either attach it by hand (Navigator > Expert Advisors > MWS > MWS_Feed, drag onto any chart),"
    echo "or run: scripts/start_mt5_feed.sh --restart   (closes MT5 gracefully and reopens it with the feed)"
    exit 2
  fi
  echo "Closing MetaTrader 5 gracefully..."
  "$WINE" taskkill /im terminal64.exe >/dev/null 2>&1
  for i in {1..30}; do mt5_running || break; sleep 1; done
fi

# 1. install / update the expert from the repo copy and compile it when the source is newer
EXP="$MTDIR/MQL5/Experts/MWS"; mkdir -p "$EXP"
if [[ ! -f "$EXP/MWS_Feed.mq5" ]] || ! cmp -s "$HERE/mt5/MWS_Feed.mq5" "$EXP/MWS_Feed.mq5" || [[ ! -f "$EXP/MWS_Feed.ex5" ]] || [[ "$EXP/MWS_Feed.mq5" -nt "$EXP/MWS_Feed.ex5" ]]; then
  cp "$HERE/mt5/MWS_Feed.mq5" "$EXP/MWS_Feed.mq5"
  echo "Compiling MWS_Feed..."
  rm -f "$EXP/compile.log"
  # relative paths: metaeditor ignores /compile: paths that contain spaces ("Program Files")
  (cd "$MTDIR" && "$WINE" metaeditor64.exe '/compile:MQL5\Experts\MWS\MWS_Feed.mq5' '/log:MQL5\Experts\MWS\compile.log' >/dev/null 2>&1)
  res=$(iconv -f UTF-16 -t UTF-8 "$EXP/compile.log" 2>/dev/null | grep -a "Result:" | tail -1)
  echo "  ${res:-compile log not found}"
  [[ "$res" == *" 0 errors"* ]] || { echo "Compile failed: see $EXP/compile.log"; exit 3; }
fi

# 2. startup config: open a $SYMBOL M1 chart with MWS_Feed attached; experts on, Algo Trading (live trading) off
CFG="$MTDIR/config/mws_feed.ini"
cat > "$CFG" <<INI
[Experts]
AllowLiveTrading=0
AllowDllImport=0
Enabled=1
Account=0
Profile=0
[StartUp]
Expert=MWS\\MWS_Feed
Symbol=$SYMBOL
Period=M1
INI

# 3. launch (detached) and wait for the first ticks
echo "Starting MetaTrader 5 with MWS_Feed on $SYMBOL M1..."
nohup "$WINE" "$MTDIR/terminal64.exe" "/config:$WIN_MT\\config\\mws_feed.ini" >/dev/null 2>&1 &
for i in {1..90}; do
  sleep 1
  if (( $(feed_age) < 5 )); then
    n=$(grep -o '"s":' "$MTDIR/MQL5/Files/mws/symbols.json" 2>/dev/null | wc -l | tr -d ' ')
    echo "MT5 feed live after ${i}s: $n symbols. MWS Charts picks it up automatically."
    exit 0
  fi
done
LOG="$MTDIR/logs/$(date +%Y%m%d).log"
if iconv -f UTF-16 -t UTF-8 "$LOG" 2>/dev/null | grep -a -q "authorization on .* failed"; then
  echo "MT5 started and MWS_Feed is attached, but the broker login failed:"
  iconv -f UTF-16 -t UTF-8 "$LOG" 2>/dev/null | grep -a "authorization on" | tail -1 | sed 's/^.*Network[[:space:]]*/  /'
  echo "Log in once in MT5 (File > Login to Trade Account, or open a new demo account), then run this again."
  exit 5
fi
echo "MT5 started but no ticks after 90 s. Check in MT5: are you logged in (bottom-right connection status)?"
echo "Is MWS_Feed on the $SYMBOL chart (Experts tab shows 'MWS_Feed started')? If your broker names gold"
echo "differently, run: MT5_SYMBOL=XAUUSDm scripts/start_mt5_feed.sh --restart"
exit 4

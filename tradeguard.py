# ============================================================================
# TradeGuard - Open Source Protector Bot for Retail Traders
# ============================================================================
# Project: TradeGuard - Protect African traders from pumps, scams, liquidation
# License: MIT - Free, Open Source, For Everyone
# Author: King Sam / DesignXtraordinary - Lagos, Nigeria
# Based on: V22 BREATH Bot (running non-stop since September 2026)
# Transformed from: Signal Bot -> Protection Bot
#
# WHAT IT DOES:
# 1. PUMP DETECTOR - Warns if a coin is being pumped before you buy
# 2. LIQUIDATION RISK CALCULATOR - Shows how close you are to liquidation
# 3. FAKE PROFIT CHECKER - Debunks impossible profit claims
# 4. BREATH MONITOR - Monitors market breath and warns of reversal, NOT signals
#
# WHAT IT DOES NOT DO:
# - No real money trading
# - No "BUY NOW" signals
# - No financial advice - Educational only
# - No profit promises
#
# STACK: Python + Flask/W SGI + Bitget Public API + Telegram
# HOSTING: PythonAnywhere Free + UptimeRobot Free = $0 cost
# ============================================================================

import time, threading, requests, json, os, hashlib
from datetime import datetime, timedelta, timezone

# --- CONFIG - CHANGE THESE FOR YOUR SETUP ---
SYMBOL = "SOLUSDT"
PRODUCT_TYPE = "USDT-FUTURES"
CAPITAL_START = 15.0  # Example capital for education only, NOT real trading
LEVERAGE = 10
TP_PCT = 0.50
EARLY_PCT = 0.18
FEE_PCT = 0.06
SL_PCT = 0.15
MAX_HOLD = 60
LOOP_SEC = 15
ENTRY_NEAR_PCT = 0.03
WICK_END_PCT = 0.02
MAX_SPREAD_PCT = 0.02
MAX_CANDLE_AGE_SEC = 120
STALL_MAX = 2
EXIT_COOLDOWN_SEC = 60
MARKET_TIMEOUT = 8
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tradeguard_state.json")
LEADER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tradeguard.lock")
LEADER_STALE_SEC = 45
LEADER_STALE_ALIVE_SEC = 120

# --- SECRETS - NEVER COMMIT REAL VALUES TO GITHUB ---
# For Mozilla demo, use environment variables or fill on PythonAnywhere only
BOT_TOKEN = os.environ.get("TELEGRAM_TOKEN", "REMOVED")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "REMOVED")

LAGOS = timezone(timedelta(hours=1))
def now_str(): return datetime.now(LAGOS).strftime('%H:%M:%S')
HEADERS = {"User-Agent": "Mozilla/5.0"}

DEFAULT_POSITION = {"in_trade": False, "direction": "", "entry": 0.0, "tp_rate": 0.0, "early_rate": 0.0, "sl_rate": 0.0, "liq_price": 0.0, "entry_time": 0, "last_profit": -99.0, "stall_count": 0, "last_live": 0.0, "best_profit": -99.0, "manual_sl_hit": False, "blocked": False, "blocked_reason": "", "blocked_until": 0, "sl_confirm": 0, "peak_bid": 0.0, "pending_dir": "", "pending_price": 0.0, "pending_time": 0, "pending_low": 0.0, "pending_high": 0.0, "entry_vol": 0.0}
POSITION = dict(DEFAULT_POSITION)
LOOP_STARTED = False
LOCK = threading.RLock()
START_LOCK = threading.Lock()
_LAST_MTIME = 0.0
_LAST_HASH = ""
_LAST_ALERT_KEY = ""

def _state_hash(t):
    try: return hashlib.md5(t.encode()).hexdigest()
    except Exception: return ""

def save_state():
    global _LAST_MTIME, _LAST_HASH
    with LOCK:
        try:
            text = json.dumps(POSITION, sort_keys=True)
            _LAST_HASH = _state_hash(text)
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w") as f:
                f.write(text)
                f.flush()
                try: os.fsync(f.fileno())
                except Exception: pass
            os.replace(tmp, STATE_FILE)
            try: _LAST_MTIME = os.path.getmtime(STATE_FILE)
            except Exception: pass
        except Exception as e: print(f"SAVE ERR {e}", flush=True)

def _validate_position():
    if POSITION.get("in_trade"):
        e = POSITION.get("entry", 0.0); tp = POSITION.get("tp_rate", 0.0); sl = POSITION.get("sl_rate", 0.0); d = POSITION.get("direction", "")
        if d not in ("LONG", "SHORT"): return False
        if not isinstance(e, (int, float)) or e <= 0 or e > 100000: return False
        if d == "LONG" and not (tp > e > sl): return False
        if d == "SHORT" and not (tp < e < sl): return False
        if not POSITION.get("entry_time", 0): POSITION["entry_time"] = time.time()
    return True

def _apply_loaded(data):
    if not isinstance(data, dict): return
    for k in DEFAULT_POSITION:
        if k in data: POSITION[k] = data[k]
    if POSITION["in_trade"] and POSITION.get("peak_bid", 0.0) <= 0:
        POSITION["peak_bid"] = POSITION["entry"]

def refresh_state(allow_reset=True):
    global _LAST_MTIME, _LAST_HASH
    try:
        if not os.path.exists(STATE_FILE): return
        with open(STATE_FILE, "r") as f: text = f.read()
        if not text or not text.strip(): return
        h = _state_hash(text)
        if h and h == _LAST_HASH: return
        try: data = json.loads(text)
        except Exception: return
        _apply_loaded(data)
        if POSITION.get("blocked") and POSITION.get("blocked_until") == 0:
            POSITION["blocked"] = False; POSITION["blocked_reason"] = ""; POSITION["blocked_until"] = 0; POSITION["in_trade"] = False; POSITION["manual_sl_hit"] = False
            clear_pending()
            save_state(); _LAST_HASH = _state_hash(json.dumps(POSITION, sort_keys=True)); return
        if not _validate_position():
            if allow_reset: reset_position()
            return
        _LAST_HASH = h
        try: _LAST_MTIME = os.path.getmtime(STATE_FILE)
        except Exception: pass
    except Exception as e: print(f"REFRESH ERR {e}", flush=True)

def load_state():
    global _LAST_MTIME, _LAST_HASH
    try:
        if not os.path.exists(STATE_FILE): return
        with open(STATE_FILE, "r") as f: text = f.read()
        if not text or not text.strip(): return
        try: data = json.loads(text)
        except Exception:
            try: os.replace(STATE_FILE, STATE_FILE + ".corrupt")
            except Exception: pass
            return
        _LAST_HASH = _state_hash(text)
        if isinstance(data, dict):
            for k in DEFAULT_POSITION:
                if k in data: POSITION[k] = data[k]
            print(f"STATE LOADED in_trade={POSITION['in_trade']} dir={POSITION.get('direction')} entry={POSITION['entry']}", flush=True)
            if not _validate_position(): reset_position()
            elif POSITION["in_trade"]: save_state()
            if POSITION["blocked"] and POSITION["blocked_until"] != 0 and time.time() >= POSITION["blocked_until"]:
                POSITION["blocked"] = False; POSITION["blocked_reason"] = ""; POSITION["blocked_until"] = 0; POSITION["in_trade"] = False; save_state()
        try: _LAST_MTIME = os.path.getmtime(STATE_FILE)
        except Exception: pass
    except Exception as e: print(f"LOAD ERR {e}", flush=True)
load_state()

def send_tg_async(text):
    if not BOT_TOKEN or BOT_TOKEN == "REMOVED" or len(BOT_TOKEN) < 20:
        print(f"TRADEGUARD (no token): {text[:120]}", flush=True); return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for attempt in range(3):
        try:
            r = requests.post(url, json={"chat_id": CHAT_ID, "text": text}, headers=HEADERS, timeout=20)
            if r.status_code == 200: return
            print(f"TG ERR {r.status_code} attempt {attempt+1}", flush=True)
        except Exception as e: print(f"TG ERR {e} attempt {attempt+1}", flush=True)
        if attempt < 2: time.sleep(2)

def _leader_pid_alive():
    try:
        with open(LEADER_FILE, "r") as f: content = f.read().strip()
        if not content: return False
        pid = int(content.split()[0])
        if pid <= 0: return False
        try: os.kill(pid, 0); return True
        except ProcessLookupError: return False
        except PermissionError: return True
        except Exception: return False
    except Exception: return False

def try_become_leader():
    for _ in range(3):
        try:
            fd = os.open(LEADER_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try: os.write(fd, f"{os.getpid()} {time.time()}".encode())
            finally: os.close(fd)
            return True
        except FileExistsError:
            try:
                alive = _leader_pid_alive()
                try: age = time.time() - os.path.getmtime(LEADER_FILE)
                except Exception: age = 9999
                stale_limit = LEADER_STALE_ALIVE_SEC if alive else LEADER_STALE_SEC
                if age > stale_limit:
                    try: os.remove(LEADER_FILE)
                    except Exception: return False
                    continue
            except Exception: return False
            return False
        except Exception: return False
    return False

def leader_heartbeat():
    try:
        if not os.path.exists(LEADER_FILE): return False
        os.utime(LEADER_FILE, None); return True
    except Exception: return False

# --- MARKET DATA - Bitget Public API, No Key Needed ---
def get_market():
    try:
        r = requests.get("https://api.bitget.com/api/v2/mix/market/candles", params={"symbol": SYMBOL, "productType": PRODUCT_TYPE, "granularity": "1m", "limit": "20"}, headers=HEADERS, timeout=MARKET_TIMEOUT)
        r.raise_for_status(); j = r.json(); d = j.get("data")
        if not d or not isinstance(d, list) or len(d) < 7: return None, "NO DATA"
        clean = []
        for x in d:
            try: float(x[0]); float(x[1]); float(x[2]); float(x[3]); float(x[4]); float(x[5]); clean.append(x)
            except Exception: continue
        if len(clean) < 7: return None, "NO DATA"
        d = sorted(clean, key=lambda x: float(x[0]))
        closes = [float(x[4]) for x in d]; highs = [float(x[2]) for x in d]; lows = [float(x[3]) for x in d]; volumes = [float(x[5]) for x in d]
        if any(c <= 0 for c in closes): return None, "PRICE 0"
        try:
            raw_ts = float(d[-1][0]); last_ts = raw_ts / 1000.0 if raw_ts > 1000000000000 else raw_ts; candle_age = time.time() - last_ts
        except Exception: candle_age = 0
        if candle_age > MAX_CANDLE_AGE_SEC: return None, f"STALE {int(candle_age)}s"
        high_3m = max(highs[-4:-1]) if len(highs) >= 4 else highs[-1]
        low_3m = min(lows[-4:-1]) if len(lows) >= 4 else lows[-1]
        prev_close = closes[-2]; prev_prev_close = closes[-3]
        prev_green = prev_close > prev_prev_close; prev_red = prev_close < prev_prev_close
        prev_move = ((prev_close - prev_prev_close) / prev_prev_close) * 100 if prev_prev_close > 0 else 0
        prev_flat = abs(prev_move) < 0.10
        vol_now = volumes[-2] if len(volumes) >= 2 else volumes[-1]
        vol_prev = volumes[-7:-2] if len(volumes) >= 7 else volumes[:-2]
        vol_avg = sum(vol_prev) / len(vol_prev) if vol_prev else vol_now
        vol_ok = (vol_now >= vol_avg * 1.2 if vol_avg > 0 else False)
        vol_ratio = (vol_now / vol_avg) if vol_avg > 0 else 0
        r2 = requests.get("https://api.bitget.com/api/v2/mix/market/tickers", params={"symbol": SYMBOL, "productType": PRODUCT_TYPE}, headers=HEADERS, timeout=MARKET_TIMEOUT)
        r2.raise_for_status(); j2 = r2.json(); d2 = j2.get("data")
        if not d2: return None, "NO TICKER"
        if isinstance(d2, dict): tick = d2
        elif isinstance(d2, list) and len(d2) > 0:
            tick = None
            for t in d2:
                if isinstance(t, dict) and t.get("symbol") == SYMBOL: tick = t; break
            if tick is None: tick = d2[0]
        else: return None, "NO TICKER"
        try: last_pr = float(tick.get("lastPr") or closes[-1]); best_bid = float(tick.get("bidPr") or last_pr); best_ask = float(tick.get("askPr") or last_pr)
        except Exception: return None, "TICKER PARSE"
        if last_pr <= 0 or best_bid <= 0 or best_ask <= 0: return None, "TICKER 0"
        if best_ask < best_bid: return None, "CROSSED BOOK"
        spread_pct = ((best_ask - best_bid) / best_bid) * 100 if best_bid > 0 else 99
        price_mid = (best_bid + best_ask) / 2.0
        move_pct = ((price_mid - prev_close) / prev_close) * 100 if prev_close > 0 else 0
        is_green = price_mid > prev_close; is_red = price_mid < prev_close
        dist_low = ((price_mid - low_3m) / low_3m) * 100 if low_3m > 0 else 99
        dist_high = ((high_3m - price_mid) / high_3m) * 100 if high_3m > 0 else 99
        top_wick = max(0.0, ((highs[-1] - price_mid) / price_mid) * 100) if price_mid > 0 else 0
        bottom_wick = max(0.0, ((price_mid - lows[-1]) / price_mid) * 100) if price_mid > 0 else 0
        sellers_coming = top_wick >= 0.03; buyers_coming = bottom_wick >= 0.03
        return (price_mid, best_bid, best_ask, spread_pct, vol_ok, vol_ratio, move_pct, prev_move, prev_green, prev_red, prev_flat, is_green, is_red, sellers_coming, buyers_coming, top_wick, bottom_wick, low_3m, high_3m, dist_low, dist_high, prev_close), "OK"
    except Exception as e: return None, f"MARKET ERR {e}"

# --- RISK MATH - Used for Protection, Not Trading ---
def calc_rates(entry, direction):
    if direction == "LONG":
        tp_rate = entry * (1 + TP_PCT / 100); early_rate = entry * (1 + EARLY_PCT / 100); sl_rate = entry * (1 - SL_PCT / 100); liq_price = entry * (1 - 1.0/LEVERAGE + 0.005)
    else:
        tp_rate = entry * (1 - TP_PCT / 100); early_rate = entry * (1 - EARLY_PCT / 100); sl_rate = entry * (1 + SL_PCT / 100); liq_price = entry * (1 + 1.0/LEVERAGE - 0.005)
    net_tp_pct = TP_PCT - FEE_PCT; net_tp_cent = CAPITAL_START * (net_tp_pct / 100) * LEVERAGE
    net_early_pct = EARLY_PCT - FEE_PCT; net_early_cent = CAPITAL_START * (net_early_pct / 100) * LEVERAGE
    return tp_rate, early_rate, sl_rate, liq_price, net_tp_pct, net_tp_cent, net_early_pct, net_early_cent

# --- FAKE PROFIT CHECKER - NEW FOR MOZILLA ---
def check_fake_profit_claim(claimed_pct_per_week):
    # Math: To make X% per week with 0.5% TP per trade, how many wins needed?
    # Simple educational model: assumes 0.5% TP, 0.15% SL, 10x leverage, fees included
    # This debunks "200% per week" claims
    try:
        claimed = float(claimed_pct_per_week)
    except Exception:
        return "Send a number like /check 200 to check if 200% per week is possible"
    if claimed <= 0:
        return "Claim must be > 0"
    # Net per winning trade with 10x: (0.50 - 0.06) * 10 = 4.4% on capital
    net_per_win = (TP_PCT - FEE_PCT) * LEVERAGE  # 4.4%
    # Net per losing trade: (-0.15 - 0.06) * 10 = -2.1%
    net_per_loss = (-SL_PCT - FEE_PCT) * LEVERAGE
    # How many net wins needed to reach claimed?
    wins_needed = claimed / net_per_win if net_per_win > 0 else 999
    # Even with 100% win rate, need this many trades per week
    if claimed > 50:
        verdict = "🚨 IMPOSSIBLE / SCAM LIKELY"
        reason = f"To make {claimed:.0f}% in 1 week, you need {wins_needed:.0f} winning trades with ZERO losses. No trader in history has 100% win rate for a week. Real bots win 40-55%."
    elif claimed > 20:
        verdict = "⚠️ HIGHLY UNLIKELY - EXTREME RISK"
        reason = f"Needs {wins_needed:.0f} wins, zero losses. To try this, you must use 10x+ leverage. One SL wipes 2.1% of capital. 5 losses in a row = -10.5%."
    else:
        verdict = "✅ POSSIBLE BUT RISKY"
        reason = f"Needs ~{wins_needed:.0f} wins. Still requires 10x leverage and perfect discipline. Most traders lose at 10x."
    return f"{verdict}\nClaim: {claimed:.0f}% per week\nMath: 1 win = +{net_per_win:.1f}% on $15 capital, 1 loss = {net_per_loss:.1f}%\n{reason}\nEducational only - TradeGuard"

def clear_pending():
    POSITION["pending_dir"] = ""; POSITION["pending_price"] = 0.0; POSITION["pending_time"] = 0; POSITION["pending_low"] = 0.0; POSITION["pending_high"] = 0.0

def reset_position():
    global _LAST_ALERT_KEY
    with LOCK:
        POSITION.clear(); POSITION.update(dict(DEFAULT_POSITION))
        _LAST_ALERT_KEY = ""; save_state()

def _is_cooldown_expired(): return bool(POSITION["blocked"] and (POSITION["blocked_until"] == 0 or time.time() >= POSITION["blocked_until"]))
def check_cooldown_expired():
    if _is_cooldown_expired(): reset_position(); return True
    return False

def block_cooldown(entry, sl_rate, reason, direction=""):
    now = time.time()
    POSITION["in_trade"] = False; POSITION["direction"] = direction; POSITION["entry"] = entry; POSITION["tp_rate"] = 0.0; POSITION["early_rate"] = 0.0; POSITION["sl_rate"] = sl_rate; POSITION["entry_time"] = 0; POSITION["last_profit"] = -99.0; POSITION["stall_count"] = 0; POSITION["last_live"] = 0.0; POSITION["best_profit"] = -99.0; POSITION["manual_sl_hit"] = False; POSITION["blocked"] = True; POSITION["blocked_reason"] = reason; POSITION["blocked_until"] = now + EXIT_COOLDOWN_SEC; POSITION["sl_confirm"] = 0; POSITION["peak_bid"] = 0.0; POSITION["entry_vol"] = 0.0; clear_pending(); save_state()

def block_after_manual_sl(entry, sl_rate, direction=""):
    now = time.time()
    POSITION["in_trade"] = False; POSITION["direction"] = direction; POSITION["entry"] = entry; POSITION["tp_rate"] = 0.0; POSITION["early_rate"] = 0.0; POSITION["sl_rate"] = sl_rate; POSITION["entry_time"] = 0; POSITION["last_profit"] = -99.0; POSITION["stall_count"] = 0; POSITION["last_live"] = 0.0; POSITION["best_profit"] = -99.0; POSITION["manual_sl_hit"] = True; POSITION["blocked"] = True; POSITION["blocked_reason"] = "MANUAL SL HIT"; POSITION["blocked_until"] = now + EXIT_COOLDOWN_SEC; POSITION["sl_confirm"] = 0; POSITION["peak_bid"] = 0.0; POSITION["entry_vol"] = 0.0; clear_pending(); save_state()

# --- CORE PROTECTOR LOGIC - Transformed from V22 Signal Logic ---
def make_msg(test_mode=False):
    with LOCK:
        refresh_state(allow_reset=not test_mode); check_cooldown_expired()
        if POSITION["blocked"] and not test_mode:
            left = int(POSITION["blocked_until"] - time.time()); return f"⏸️ COOLDOWN - PROTECTION PAUSE {POSITION['blocked_reason']} {max(0, left)}s LEFT | {now_str()}"
    fetch_start = time.time(); market, info = get_market()
    if not market: return f"SKIP {info} | {now_str()}"
    price_mid, bid, ask, spread, vol_ok, vol_ratio, move, prev_move, prev_green, prev_red, prev_flat, is_green, is_red, sellers_coming, buyers_coming, top_wick, bottom_wick, low_3m, high_3m, dist_low, dist_high, prev_close = market
    now = fetch_start
    with LOCK:
        refresh_state(allow_reset=not test_mode); check_cooldown_expired()
        if test_mode:
            if POSITION["blocked"]: return f"TEST - COOLDOWN {POSITION['blocked_reason']} BID {bid:.4f} | {now_str()}"
            if POSITION["in_trade"]: return f"TEST - MONITORING {POSITION['direction']} ENTRY {POSITION['entry']:.4f} LIQ {POSITION['liq_price']:.4f} BID {bid:.4f} | {now_str()}"
            return f"TEST - NO BREATH MID {price_mid:.4f} PREV {prev_close:.4f} VOL {vol_ratio:.2f}x SPREAD {spread:.3f}% | {now_str()}"
        if POSITION["blocked"]:
            left = int(POSITION["blocked_until"] - time.time()); return f"⏸️ COOLDOWN {POSITION['blocked_reason']} {max(0, left)}s LEFT | {now_str()}"
        # PUMP DETECTION
        if vol_ratio >= 3.0 and abs(move) >= 0.50:
            return f"🚨 TRADEGUARD PUMP WARNING - {SYMBOL}\nPrice {price_mid:.4f} Move {move:+.3f}% in 1m\nVolume {vol_ratio:.2f}x normal - NOT NORMAL\nClassic pump pattern. DO NOT BUY NOW.\nYou will be exit liquidity.\nEducational only | {now_str()}"
        if POSITION["in_trade"]:
            if not _validate_position(): reset_position(); return f"SKIP INVALID - RESET | {now_str()}"
            entry = POSITION["entry"]; tp_rate = POSITION["tp_rate"]; early_rate = POSITION["early_rate"]; sl_rate = POSITION["sl_rate"]; direction = POSITION["direction"]; hold = now - POSITION["entry_time"]
            price = bid if direction == "LONG" else ask
            profit_pct = ((price - entry) / entry) * 100 if direction == "LONG" else ((entry - price) / entry) * 100
            net_pct = (profit_pct - FEE_PCT) * LEVERAGE; net_cent = CAPITAL_START * net_pct / 100
            if POSITION.get("peak_bid", 0.0) <= 0: POSITION["peak_bid"] = price
            if direction == "LONG" and price > POSITION["peak_bid"]: POSITION["peak_bid"] = price
            if direction == "SHORT" and price < POSITION["peak_bid"]: POSITION["peak_bid"] = price
            wick_live = abs((POSITION["peak_bid"] - price) / price * 100) if price > 0 else 0
            breath_wick = (top_wick >= WICK_END_PCT or wick_live >= WICK_END_PCT) if direction == "LONG" else (bottom_wick >= WICK_END_PCT or wick_live >= WICK_END_PCT)
            vol_dropping = vol_ratio < 1.0 and POSITION.get("entry_vol", 0) > 0 and vol_ratio < POSITION["entry_vol"] * 0.8
            POSITION["last_live"] = price
            if POSITION["best_profit"] == -99.0: POSITION["best_profit"] = profit_pct; POSITION["stall_count"] = 0
            elif profit_pct > POSITION["best_profit"] + 0.01: POSITION["best_profit"] = profit_pct; POSITION["stall_count"] = 0
            else:
                if POSITION["last_profit"] != -99.0 and profit_pct <= POSITION["last_profit"] + 0.01: POSITION["stall_count"] += 1
                else: POSITION["stall_count"] = 0
            POSITION["last_profit"] = profit_pct
            breath_ended = breath_wick or (POSITION["stall_count"] >= STALL_MAX) or vol_dropping
            _, _, _, liq_price, _, _, _, _ = calc_rates(entry, direction)
            if hold >= MAX_HOLD:
                block_cooldown(entry, sl_rate, "60s BREATH OVER", direction)
                return f"⏱️ TRADEGUARD - BREATH OVER {direction}\nEntry {entry:.4f} Now {price:.4f} Hold {int(hold)}s\nBreath is over. Do not chase.\nLiq was ~{liq_price:.4f} - You were {abs((entry-liq_price)/entry*100):.1f}% away from liquidation | {now_str()}"
            if profit_pct >= TP_PCT:
                block_cooldown(entry, sl_rate, "TP CAP REACHED", direction)
                return f"✅ TRADEGUARD - BREATH FULLY DONE {direction}\nEntry {entry:.4f} Now {price:.4f}\nThis breath reached max +{TP_PCT}% target. DO NOT ENTER NOW - Late entry = you buy the top. | {now_str()}"
            if profit_pct >= EARLY_PCT and breath_ended:
                block_cooldown(entry, sl_rate, "BREATH END - REVERSAL RISK", direction)
                why = "SELLERS WICK AT TOP" if breath_wick else "VOLUME DROPPING" if vol_dropping else "STALL - BREATH STALLED"
                return f"⚠️ TRADEGUARD - REVERSAL WARNING {direction}\nEntry {entry:.4f} Now {price:.4f} Profit +{profit_pct:.2f}%\nReason: {why}\nIf you are in, reversal risk HIGH. If you are NOT in, DO NOT ENTER NOW.\nLiq ~{liq_price:.4f} | {now_str()}"
            sl_hit = (price <= sl_rate) if direction == "LONG" else (price >= sl_rate)
            if sl_hit:
                POSITION["sl_confirm"] += 1
                if POSITION["sl_confirm"] >= 2:
                    block_after_manual_sl(entry, sl_rate, direction)
                    return f"🛑 TRADEGUARD - SL HIT CONFIRMED 2x {direction}\nEntry {entry:.4f} Price {price:.4f} SL {sl_rate:.4f}\nThis breath FAILED. If anyone sold you a signal for this, it was a losing signal.\nLoss would be {net_pct:.2f}% = {net_cent:.2f} CENT on $15 with 10x\nThis is why 10x is dangerous | {now_str()}"
                save_state(); return f"⚠️ SL WARNING 1/2 {direction} ENTRY {entry:.4f} PRICE {price:.4f} SL {sl_rate:.4f} | {now_str()}"
            else:
                if POSITION["sl_confirm"] != 0: POSITION["sl_confirm"] = 0
            save_state()
            return f"👀 TRADEGUARD MONITORING {direction} {LEVERAGE}x\nEntry {entry:.4f} Price {price:.4f} Liq ~{liq_price:.4f}\nProfit +{profit_pct:.2f}% | Hold {int(hold)}s | Pullback {wick_live:.3f}%\nRisk: If price moves {abs((price-liq_price)/price*100):.2f}% against you, liquidation.\nEducational monitor only | {now_str()}"
        if spread > MAX_SPREAD_PCT: clear_pending(); save_state(); return f"⏸️ SKIP SPREAD {spread:.3f}% | {now_str()}"
        if not vol_ok: clear_pending(); save_state(); return f"⏸️ SKIP NO VOLUME {vol_ratio:.2f}x | {now_str()}"
        long_start = (0 <= dist_low <= ENTRY_NEAR_PCT and is_green and (0.01 <= move <= 0.10) and (prev_flat or prev_red) and not sellers_coming)
        short_start = (0 <= dist_high <= ENTRY_NEAR_PCT and is_red and (-0.10 <= move <= -0.01) and (prev_flat or prev_green) and not buyers_coming)
        if POSITION.get("pending_dir"):
            pd = POSITION["pending_dir"]
            if now - POSITION["pending_time"] > 30: clear_pending(); save_state(); return f"⏸️ PENDING {pd} EXPIRED - BREATH DID NOT CONFIRM, NO ENTRY - GOOD, YOU AVOIDED FAKE BREATH | {now_str()}"
            if pd == "LONG" and long_start:
                entry_price = ask
                if abs((entry_price - POSITION["pending_price"]) / POSITION["pending_price"] * 100) > 0.10: clear_pending(); save_state(); return f"⏸️ PENDING LONG CANCELLED - PRICE MOVED >0.10% - NO WRONG ENTRY | {now_str()}"
                tp_rate, early_rate, sl_rate, liq_price, net_tp_pct, net_tp_cent, net_early_pct, net_early_cent = calc_rates(entry_price, "LONG")
                POSITION["in_trade"] = True; POSITION["direction"] = "LONG"; POSITION["entry"] = entry_price; POSITION["tp_rate"] = tp_rate; POSITION["early_rate"] = early_rate; POSITION["sl_rate"] = sl_rate; POSITION["liq_price"] = liq_price; POSITION["entry_time"] = now; POSITION["last_profit"] = -99.0; POSITION["stall_count"] = 0; POSITION["last_live"] = bid; POSITION["best_profit"] = -99.0; POSITION["manual_sl_hit"] = False; POSITION["blocked"] = False; POSITION["blocked_reason"] = ""; POSITION["blocked_until"] = 0; POSITION["sl_confirm"] = 0; POSITION["peak_bid"] = bid; POSITION["entry_vol"] = vol_ratio; clear_pending(); save_state()
                return f"⚠️ TRADEGUARD - BREATH START DETECTED LONG\nPrice {entry_price:.4f} | Low {low_3m:.4f} | Move +{move:.3f}%\n⚠️ IF YOU ENTER LONG 10x HERE:\nLiq ~{liq_price:.4f} (only {abs((entry_price-liq_price)/entry_price*100):.2f}% away)\nSL {sl_rate:.4f} = -{SL_PCT:.2f}%\nTP Cap {tp_rate:.4f} = +{net_tp_cent:.2f} CENT on $15\nRisk/Reward POOR. 10x = liquidation risk.\nRecommendation: DON'T USE 10x. Use 2x or paper trade.\nEducational only | {now_str()}"
            if pd == "SHORT" and short_start:
                entry_price = bid
                if abs((entry_price - POSITION["pending_price"]) / POSITION["pending_price"] * 100) > 0.10: clear_pending(); save_state(); return f"⏸️ PENDING SHORT CANCELLED - PRICE MOVED >0.10% - NO WRONG ENTRY | {now_str()}"
                tp_rate, early_rate, sl_rate, liq_price, net_tp_pct, net_tp_cent, net_early_pct, net_early_cent = calc_rates(entry_price, "SHORT")
                POSITION["in_trade"] = True; POSITION["direction"] = "SHORT"; POSITION["entry"] = entry_price; POSITION["tp_rate"] = tp_rate; POSITION["early_rate"] = early_rate; POSITION["sl_rate"] = sl_rate; POSITION["liq_price"] = liq_price; POSITION["entry_time"] = now; POSITION["last_profit"] = -99.0; POSITION["stall_count"] = 0; POSITION["last_live"] = bid; POSITION["best_profit"] = -99.0; POSITION["manual_sl_hit"] = False; POSITION["blocked"] = False; POSITION["blocked_reason"] = ""; POSITION["blocked_until"] = 0; POSITION["sl_confirm"] = 0; POSITION["peak_bid"] = bid; POSITION["entry_vol"] = vol_ratio; clear_pending(); save_state()
                return f"⚠️ TRADEGUARD - BREATH START DETECTED SHORT\nPrice {entry_price:.4f} | High {high_3m:.4f} | Move {move:.3f}%\n⚠️ IF YOU ENTER SHORT 10x HERE:\nLiq ~{liq_price:.4f} (only {abs((entry_price-liq_price)/entry_price*100):.2f}% away)\nSL {sl_rate:.4f} = +{SL_PCT:.2f}%\nTP Cap {tp_rate:.4f} = +{net_tp_cent:.2f} CENT on $15\nRisk/Reward POOR. 10x = liquidation risk.\nRecommendation: DON'T USE 10x.\nEducational only | {now_str()}"
            clear_pending(); save_state(); return f"⏸️ PENDING {pd} CANCELLED - 2ND CHECK FAILED, FAKE BREATH AVOIDED - GOOD | {now_str()}"
        if long_start:
            POSITION["pending_dir"] = "LONG"; POSITION["pending_price"] = ask; POSITION["pending_time"] = now; POSITION["pending_low"] = low_3m; POSITION["pending_high"] = high_3m; save_state()
            return f"👀 TRADEGUARD WATCHING - Possible LONG Breath Forming? MID {price_mid:.4f} LOW {low_3m:.4f} DIST +{dist_low:.2f}% MOVE +{move:.3f}% | Waiting 15s confirmation, DO NOT ENTER YET | {now_str()}"
        if short_start:
            POSITION["pending_dir"] = "SHORT"; POSITION["pending_price"] = bid; POSITION["pending_time"] = now; POSITION["pending_low"] = low_3m; POSITION["pending_high"] = high_3m; save_state()
            return f"👀 TRADEGUARD WATCHING - Possible SHORT Breath Forming? MID {price_mid:.4f} HIGH {high_3m:.4f} DIST +{dist_high:.2f}% MOVE {move:.3f}% | Waiting 15s confirmation, DO NOT ENTER YET | {now_str()}"
        return f"✅ TRADEGUARD - NO DANGER - NO BREATH START\nMID {price_mid:.4f} LOW {low_3m:.4f} HIGH {high_3m:.4f} MOVE {move:+.3f}% VOL {vol_ratio:.2f}x\nMarket is calm. No pump, no breath. Safe to stay out.\nWaiting... | {now_str()}"

def loop_15sec():
    global _LAST_ALERT_KEY, LOOP_STARTED
    print("TRADEGUARD LOOP STARTED 15 SEC", flush=True)
    next_run = time.time() + LOOP_SEC
    while True:
        try:
            if not leader_heartbeat():
                print("LEADER LOST", flush=True)
                with START_LOCK: LOOP_STARTED = False
                return
            msg = make_msg()
            if msg.startswith("🚨") or msg.startswith("⚠️") or msg.startswith("🛑") or msg.startswith("✅") or msg.startswith("⏱️") or msg.startswith("👀"):
                send_tg_async(msg)
                with LOCK: _LAST_ALERT_KEY = ""
            elif ("COOLDOWN" in msg or "BLOCKED" in msg) and POSITION.get("blocked"):
                key = f"{POSITION.get('blocked_reason','')}-{int(POSITION.get('blocked_until',0))}-{POSITION.get('entry',0):.4f}"
                with LOCK:
                    if key != _LAST_ALERT_KEY: _LAST_ALERT_KEY = key; send_tg_async(msg)
            else: print(msg, flush=True)
        except Exception as e: print(f"LOOP ERR {e}", flush=True)
        now = time.time(); sleep_for = next_run - now
        if sleep_for < 0: next_run = now + 5; sleep_for = 5
        else: next_run += LOOP_SEC
        time.sleep(sleep_for)

def start_loop():
    global LOOP_STARTED
    with START_LOCK:
        if LOOP_STARTED: return
        if not try_become_leader(): return
        LOOP_STARTED = True; t = threading.Thread(target=loop_15sec, daemon=True); t.start(); print("15 SEC LOOP STARTED", flush=True)
start_loop()

# --- WSGI - PythonAnywhere Entry Point ---
def application(environ, start_response):
    try:
        start_loop()
        path = (environ.get("PATH_INFO", "/") or "/").strip().lower()
        if len(path) > 1 and path.endswith("/"): path = path[:-1]
        if path == "": path = "/"
        # Parse query string for /check?claim=200 and /risk?lev=20
        qs = environ.get("QUERY_STRING", "") or ""
        params = {}
        for part in qs.split("&"):
            if "=" in part:
                k, v = part.split("=", 1); params[k.lower()] = v

        if path == "/test":
            msg = make_msg(test_mode=True); send_tg_async(f"TEST {msg}"); body = msg.encode("utf-8")
        elif path == "/reset":
            with LOCK: refresh_state(); reset_position()
            send_tg_async("🔄 TRADEGUARD RESET - Ready - Protection Mode"); body = b"RESET DONE"
        elif path == "/status":
            with LOCK:
                refresh_state(); check_cooldown_expired()
                if POSITION["blocked"]: left = int(POSITION["blocked_until"] - time.time()); body = f"COOLDOWN {POSITION['blocked_reason']} {max(0, left)}s LEFT".encode("utf-8")
                elif POSITION["in_trade"]: body = f"MONITORING {POSITION['direction']} {LEVERAGE}x ENTRY {POSITION['entry']:.4f} LIQ {POSITION['liq_price']:.4f} SL {POSITION['sl_rate']:.4f} - EDUCATIONAL ONLY".encode("utf-8")
                else: body = b"NO BREATH - TradeGuard Monitoring - Protection Mode | /pump /risk /check"
        elif path == "/pump":
            market, info = get_market()
            if not market: body = f"PUMP CHECK FAILED {info}".encode("utf-8")
            else:
                price_mid, bid, ask, spread, vol_ok, vol_ratio, move, *_ = market
                if vol_ratio >= 3.0 and abs(move) >= 0.50:
                    body = f"🚨 PUMP WARNING {SYMBOL} Price {price_mid:.4f} Vol {vol_ratio:.2f}x Move {move:+.3f}% - DO NOT BUY - Exit Liquidity Risk".encode("utf-8")
                elif vol_ratio >= 2.0:
                    body = f"⚠️ WATCH {SYMBOL} Price {price_mid:.4f} Vol {vol_ratio:.2f}x Move {move:+.3f}% - Volume Rising, Be Careful".encode("utf-8")
                else:
                    body = f"✅ NO PUMP {SYMBOL} Price {price_mid:.4f} Vol {vol_ratio:.2f}x Move {move:+.3f}% - Normal".encode("utf-8")
        elif path == "/risk":
            lev = 10
            try: lev = int(params.get("lev", "10"))
            except Exception: lev = 10
            if lev <= 0 or lev > 100: lev = 10
            market, info = get_market()
            if not market: body = b"RISK CHECK FAILED"
            else:
                price_mid = market[0]
                # Calc liq for custom leverage
                liq_long = price_mid * (1 - 1.0/lev + 0.005)
                dist = abs((price_mid-liq_long)/price_mid*100)
                body = f"TRADEGUARD RISK CHECK {SYMBOL}\nEntry {price_mid:.4f} Leverage x{lev}\nLiq Price ~{liq_long:.4f} = {dist:.2f}% away from liquidation.\nWith x{lev}, a {dist:.2f}% move wipes you out.\nRecommendation: Use x2 or x3, or paper trade. Educational only.".encode("utf-8")
        elif path == "/check":
            claim = params.get("claim", "200")
            body = check_fake_profit_claim(claim).encode("utf-8")
        elif path == "/ping": body = b"pong - TradeGuard loop 15s running - Protection Mode"
        elif path == "/health": body = b"OK TradeGuard SOLUSDT Protection Bot - Pump + Risk + Fake Claim Checker"
        else:
            with LOCK:
                refresh_state(); check_cooldown_expired()
                if POSITION["blocked"]: left = int(POSITION["blocked_until"] - time.time()); body = f"COOLDOWN {POSITION['blocked_reason']} {max(0, left)}s LEFT".encode("utf-8")
                elif POSITION["in_trade"]: body = f"MONITORING {POSITION['direction']} ENTRY {POSITION['entry']:.4f} LIQ {POSITION['liq_price']:.4f} SL {POSITION['sl_rate']:.4f} - Educational Only".encode("utf-8")
                else: body = b"TradeGuard is live! Free Protector Bot for Traders | Try /pump /risk?lev=20 /check?claim=200 /status /test"
        start_response("200 OK", [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))])
        return [body]
    except Exception as e:
        print(f"WSGI ERR {e}", flush=True); body = b"ERR"
        start_response("200 OK", [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))])
        return [body]

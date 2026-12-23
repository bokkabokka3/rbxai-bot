import os
import time
import hmac
import hashlib
import json
import threading
import requests
from requests.adapters import HTTPAdapter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# =====================================================================
#   RBXAI v8.2 PRO — 3-ENGINE + 50/50 ALLOCATION + SMART TIME-STOP SWAP
#   Engine 1 (5m S4+MACD | 3.5R TP | BE@2.0R): SUIUSDT, XRPUSDT
#   Engine 2 (4H EMA200 + 30m SuperTrend): BTCUSDT, ETHUSDT, SOLUSDT, PAXGUSDT
#   Engine 3 (SMC+ICT V2 | 0.25% Risk | 2.5R TP | BE@1.5R): BTCUSDT, ETHUSDT
# =====================================================================
ENGINE1_SYMBOLS = ["SUIUSDT", "XRPUSDT"]
ENGINE2_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "PAXGUSDT"]  # PAXG = Gold
ENGINE3_SYMBOLS = ["BTCUSDT", "ETHUSDT"]  # Additional 5-Engine SMC+ICT V2
ALL_SYMBOLS = list(dict.fromkeys(ENGINE1_SYMBOLS + ENGINE2_SYMBOLS))  # Unique pairs

START_EQUITY = 1000.0
LEVERAGE = 5
RISK_PER_TRADE_PCT = 0.010   # 1.0% risk per trade (E1 & E2 — untouched)
MAX_MARGIN_PCT = 0.48        # ~50% per trade (48% + 48% = 96%, 4% fee buffer)
FEE_RATE_PER_SIDE = 0.0005
DAILY_MAX_LOSS_PCT = 0.03
COOLDOWN_SECONDS = 1800      # 30 minutes re-entry cooldown per pair
CONSEC_LOSS_LIMIT = 2
CONSEC_LOSS_PAUSE_SEC = 7200
MAX_OPEN_TRADES = 2          # 2 active trades (~50% + ~50%); 3rd 95%+ swaps stale trade
CHECK_INTERVAL_SEC = 5
MAX_WORKERS = 4

# Smart Time-Stop Swap Parameters
STALE_LOSS_SEC = 3600        # 60 mins stuck in -1.0% to -0.3%
STALE_BE_SEC = 5400          # 90 mins stuck in -0.25% to +0.25% (Break-Even)

# Engine 1 Parameters (S4 + MACD Turning — untouched)
RSI_BUY = 35.0
RSI_SELL = 65.0
MIN_ADX = 20.0
ATR_MULT = 3.0
RR_RATIO = 3.5
BE_TRIGGER_R = 2.0

# Engine 2 Parameters (4H EMA200 + 30m SuperTrend — untouched)
ST_PERIOD = 10
ST_MULT = 3.0

# Engine 3 Parameters (5-Engine SMC + ICT V2 — conservative)
E3_RISK_PCT = 0.0025         # 0.25% risk per trade
E3_RR_RATIO = 2.5            # 1:2.5 Risk-Reward
E3_BE_TRIGGER_R = 1.5        # Move SL to Break-Even at +1.5R

FIREBASE_URL = os.environ.get("FIREBASE_URL", "https://rbxai-crypto-default-rtdb.firebaseio.com")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

COINDCX_API_KEY = os.environ.get("COINDCX_API_KEY", "")
COINDCX_API_SECRET = os.environ.get("COINDCX_API_SECRET", "")
COINDCX_MARGIN_CURRENCY = "INR"

BINANCE_SESSION = requests.Session()
BINANCE_SESSION.mount("https://", HTTPAdapter(pool_connections=12, pool_maxsize=12))

FB_SESSION = requests.Session()
FB_SESSION.mount("https://", HTTPAdapter(pool_connections=4, pool_maxsize=4))

KLINES_CACHE = {}
CHANGE_CACHE = {}
cache_lock = threading.Lock()
klines_lock = threading.Lock()

equity = START_EQUITY
daily_start_equity = START_EQUITY
current_day = datetime.now(timezone.utc).date().isoformat()
open_trades = {}
cooldown_until = {}
consecutive_losses = 0
pause_until_ts = 0.0
wins_count = 0
losses_count = 0
gross_profit_sum = 0.0
gross_loss_sum = 0.0
peak_equity = START_EQUITY
max_drawdown_pct = 0.0

bot_status = "ACTIVE"
bot_mode = "PAPER"
auto_pilot = True
last_signal_ts = {}


def log(msg):
    now = datetime.now().strftime("%H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def send_telegram(msg):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        requests.post(
            url,
            json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"},
            timeout=5,
        )
    except Exception:
        pass


def firebase_get(path):
    try:
        r = FB_SESSION.get(f"{FIREBASE_URL}/{path}.json", timeout=5)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def firebase_patch(path, data):
    try:
        FB_SESSION.patch(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
    except Exception:
        pass


def firebase_put(path, data):
    try:
        FB_SESSION.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
    except Exception:
        pass


def firebase_post(path, data):
    try:
        FB_SESSION.post(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
    except Exception:
        pass


def load_state():
    global equity, daily_start_equity, current_day, open_trades, cooldown_until
    global consecutive_losses, pause_until_ts, wins_count, losses_count
    global gross_profit_sum, gross_loss_sum, peak_equity, max_drawdown_pct

    data = firebase_get("rbxai_bot/state")
    if isinstance(data, dict):
        equity = float(data.get("equity", START_EQUITY))
        daily_start_equity = float(data.get("daily_start_equity", equity))
        current_day = data.get("current_day", current_day)
        open_trades = data.get("open_trades") if isinstance(data.get("open_trades"), dict) else {}
        cooldown_until = data.get("cooldown_until") if isinstance(data.get("cooldown_until"), dict) else {}
        consecutive_losses = int(data.get("consecutive_losses", 0))
        pause_until_ts = float(data.get("pause_until_ts", 0.0))
        wins_count = int(data.get("wins_count", 0))
        losses_count = int(data.get("losses_count", 0))
        gross_profit_sum = float(data.get("gross_profit_sum", 0.0))
        gross_loss_sum = float(data.get("gross_loss_sum", 0.0))
        peak_equity = float(data.get("peak_equity", equity))
        max_drawdown_pct = float(data.get("max_drawdown_pct", 0.0))
        log(f"Loaded state | Bal: ${equity:.2f} | Open: {len(open_trades)} | W/L: {wins_count}/{losses_count}")
    else:
        log("No previous Firebase state found; starting fresh.")
        save_state()


def save_state():
    firebase_put("rbxai_bot/state", {
        "equity": equity,
        "daily_start_equity": daily_start_equity,
        "current_day": current_day,
        "open_trades": open_trades,
        "cooldown_until": cooldown_until,
        "consecutive_losses": consecutive_losses,
        "pause_until_ts": pause_until_ts,
        "wins_count": wins_count,
        "losses_count": losses_count,
        "gross_profit_sum": round(gross_profit_sum, 2),
        "gross_loss_sum": round(gross_loss_sum, 2),
        "peak_equity": round(peak_equity, 2),
        "max_drawdown_pct": round(max_drawdown_pct, 2),
    })


def place_coindcx_order(symbol, side, quantity, leverage):
    if not COINDCX_API_KEY or not COINDCX_API_SECRET:
        return None
    url = "https://api.coindcx.com/exchange/v1/derivatives/futures/orders/create"
    pair = f"B-{symbol.replace('USDT', '')}_USDT"
    cdx_side = "buy" if side == "LONG" else "sell"
    body = {
        "timestamp": int(time.time() * 1000),
        "order": {
            "side": cdx_side,
            "pair": pair,
            "order_type": "market_order",
            "total_quantity": quantity,
            "leverage": leverage,
            "margin_currency_short_name": COINDCX_MARGIN_CURRENCY
        }
    }
    json_body = json.dumps(body, separators=(",", ":"))
    signature = hmac.new(bytes(COINDCX_API_SECRET, "utf-8"), json_body.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json", "X-AUTH-APIKEY": COINDCX_API_KEY, "X-AUTH-SIGNATURE": signature}
    try:
        res = requests.post(url, data=json_body, headers=headers, timeout=8)
        log(f"CoinDCX Order ({pair} {cdx_side}): {res.status_code}")
        return res.json()
    except Exception as e:
        log(f"CoinDCX API Error: {e}")
        return None


def get_klines(symbol, interval="5m", limit=250):
    now = time.time()
    ttl = 900 if interval == "4h" else (300 if interval == "1h" else (60 if interval == "30m" else (30 if interval == "15m" else 0)))
    if ttl > 0:
        with klines_lock:
            cached = KLINES_CACHE.get((symbol, interval))
            if cached and (now - cached[0] < ttl):
                return cached[1]

    url = f"https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    try:
        res = BINANCE_SESSION.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json()
            if ttl > 0:
                with klines_lock:
                    KLINES_CACHE[(symbol, interval)] = (now, data)
            return data
    except Exception:
        pass
    return []


def get_crypto_24h_changes_bulk():
    try:
        res = BINANCE_SESSION.get("https://data-api.binance.vision/api/v3/ticker/24hr", timeout=4)
        if res.status_code == 200:
            data = res.json()
            updates = {}
            sym_set = set(ALL_SYMBOLS)
            for item in data:
                s = item.get("symbol")
                if s in sym_set:
                    updates[s] = round(float(item.get("priceChangePercent", 0)), 2)
            with cache_lock:
                CHANGE_CACHE.update(updates)
    except Exception:
        pass


def calc_ema(values, period):
    k = 2 / (period + 1)
    ema = values[0]
    out = [ema]
    for v in values[1:]:
        ema = v * k + ema * (1 - k)
        out.append(ema)
    return out


def calc_macd_hist_series(values):
    e12 = calc_ema(values, 12)
    e26 = calc_ema(values, 26)
    macd = [e12[i] - e26[i] for i in range(len(values))]
    sig = calc_ema(macd, 9)
    return [macd[i] - sig[i] for i in range(len(values))]


def calc_rsi_series(values, period=14):
    rsi = [50.0] * len(values)
    if len(values) < period + 2:
        return rsi
    gains, losses = 0.0, 0.0
    for i in range(1, period + 1):
        diff = values[i] - values[i - 1]
        if diff >= 0: gains += diff
        else: losses -= diff
    avg_gain, avg_loss = gains / period, losses / period
    rsi[period] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    for i in range(period + 1, len(values)):
        diff = values[i] - values[i - 1]
        g = diff if diff > 0 else 0.0
        l = -diff if diff < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
        rsi[i] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    return rsi


def calc_atr_series(h, l, c, period=14):
    atr = [0.0] * len(c)
    if len(c) < period + 1:
        return atr
    trs = [h[0] - l[0]]
    for i in range(1, len(c)):
        trs.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
    cur = sum(trs[:period]) / period
    atr[period - 1] = cur
    for i in range(period, len(c)):
        cur = (cur * (period - 1) + trs[i]) / period
        atr[i] = cur
    return atr


def calc_adx_series(h, l, c, period=14):
    n = len(c)
    adx = [0.0] * n
    if n < period * 2 + 2:
        return adx
    plus_dm, minus_dm, tr = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        up = h[i] - h[i - 1]
        dn = l[i - 1] - l[i]
        plus_dm[i] = up if (up > dn and up > 0) else 0.0
        minus_dm[i] = dn if (dn > up and dn > 0) else 0.0
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    atr_s = sum(tr[1:period + 1])
    p_s = sum(plus_dm[1:period + 1])
    m_s = sum(minus_dm[1:period + 1])
    dx_list = []
    for i in range(period + 1, n):
        atr_s = atr_s - (atr_s / period) + tr[i]
        p_s = p_s - (p_s / period) + plus_dm[i]
        m_s = m_s - (m_s / period) + minus_dm[i]
        p_di = 100 * (p_s / atr_s) if atr_s > 0 else 0
        m_di = 100 * (m_s / atr_s) if atr_s > 0 else 0
        dx = 100 * abs(p_di - m_di) / (p_di + m_di) if (p_di + m_di) > 0 else 0
        dx_list.append(dx)
        if len(dx_list) == period: adx[i] = sum(dx_list) / period
        elif len(dx_list) > period: adx[i] = ((adx[i - 1] * (period - 1)) + dx) / period
    return adx


def calc_supertrend(h, l, c, period=10, mult=3.0):
    atr = calc_atr_series(h, l, c, period)
    n = len(c)
    st_dir = [1] * n
    upper = [0.0] * n
    lower = [0.0] * n
    for i in range(period, n):
        hl2 = (h[i] + l[i]) / 2.0
        basic_u = hl2 + mult * atr[i]
        basic_l = hl2 - mult * atr[i]
        upper[i] = basic_u if (i == period or basic_u < upper[i - 1] or c[i - 1] > upper[i - 1]) else upper[i - 1]
        lower[i] = basic_l if (i == period or basic_l > lower[i - 1] or c[i - 1] < lower[i - 1]) else lower[i - 1]
        if i == period:
            st_dir[i] = 1
        elif st_dir[i - 1] == 1:
            st_dir[i] = -1 if c[i] < lower[i] else 1
        else:
            st_dir[i] = 1 if c[i] > upper[i] else -1
    return st_dir, atr


def fmt_price(p):
    if p >= 1000: return round(p, 2)
    elif p >= 10: return round(p, 3)
    return round(p, 4)


# =====================================================================
#  ENGINE 1: S4 + MACD TURNING (UNTOUCHED ORIGINAL LOGIC)
# =====================================================================
def analyze_engine1(symbol):
    k1h = get_klines(symbol, "1h", 250)
    k5 = get_klines(symbol, "5m", 250)
    if len(k1h) < 205 or len(k5) < 210:
        return None

    c1h = [float(x[4]) for x in k1h[:-1]]
    h1_bull = c1h[-1] > calc_ema(c1h, 200)[-1]

    live_price = float(k5[-1][4])
    k5_closed = k5[:-1]
    candle_ts = int(k5_closed[-1][0])

    o = [float(x[1]) for x in k5_closed]
    h = [float(x[2]) for x in k5_closed]
    l = [float(x[3]) for x in k5_closed]
    c = [float(x[4]) for x in k5_closed]

    ema50 = calc_ema(c, 50)[-1]
    ema200 = calc_ema(c, 200)[-1]
    rsi_arr = calc_rsi_series(c, 14)
    rsi_now, rsi_prev = rsi_arr[-1], rsi_arr[-2]
    atr_val = calc_atr_series(h, l, c, 14)[-1]
    adx_val = calc_adx_series(h, l, c, 14)[-1]
    macd_arr = calc_macd_hist_series(c)
    mh_now, mh_prev = macd_arr[-1], macd_arr[-2]

    op, cl = o[-1], c[-1]
    direction = "LONG" if h1_bull else "SHORT"

    radar_pct = 20
    tags = [f"1H-{'BULL' if h1_bull else 'BEAR'}"]
    if (h1_bull and ema50 > ema200 and cl > ema200) or ((not h1_bull) and ema50 < ema200 and cl < ema200):
        radar_pct += 25
        tags.append("EMA-OK")
    if adx_val >= MIN_ADX:
        radar_pct += 15
        tags.append(f"ADX:{adx_val:.0f}")
    if (h1_bull and mh_now > mh_prev) or ((not h1_bull) and mh_now < mh_prev):
        radar_pct += 10
        tags.append("MACD-OK")
    if (h1_bull and rsi_now <= 42) or ((not h1_bull) and rsi_now >= 58):
        radar_pct += 15
        tags.append("RSI-ZONE")

    action = "HOLD"
    if adx_val >= MIN_ADX and atr_val > 0 and last_signal_ts.get(f"E1_{symbol}") != candle_ts:
        if h1_bull and ema50 > ema200 and cl > ema200 and rsi_prev <= RSI_BUY and rsi_now > RSI_BUY and cl > op and mh_now > mh_prev:
            action = "LONG"
            radar_pct = 95
            tags.append("S4-BUY")
        elif (not h1_bull) and ema50 < ema200 and cl < ema200 and rsi_prev >= RSI_SELL and rsi_now < RSI_SELL and cl < op and mh_now < mh_prev:
            action = "SHORT"
            radar_pct = 95
            tags.append("S4-SELL")

    risk_dist = atr_val * ATR_MULT if atr_val > 0 else live_price * 0.01
    status = "[E1:S4] " + "+".join(tags[:3]) + f" | RSI:{rsi_now:.1f}"

    return {
        "symbol": symbol, "engine": "E1", "action": action, "direction": direction,
        "price": fmt_price(live_price), "radar_pct": min(99, radar_pct), "status": status,
        "sl_long": fmt_price(live_price - risk_dist), "sl_short": fmt_price(live_price + risk_dist),
        "risk_dist": risk_dist, "candle_ts": candle_ts, "st_dir": 0,
    }


# =====================================================================
#  ENGINE 2: 4H EMA200 + 30m SUPERTREND (UNTOUCHED ORIGINAL LOGIC)
# =====================================================================
def analyze_engine2(symbol):
    k4h = get_klines(symbol, "4h", 250)
    k30 = get_klines(symbol, "30m", 150)
    if len(k4h) < 205 or len(k30) < 60:
        return None

    c4h = [float(x[4]) for x in k4h[:-1]]
    h4_bull = c4h[-1] > calc_ema(c4h, 200)[-1]

    live_price = float(k30[-1][4])
    k30_closed = k30[:-1]
    candle_ts = int(k30_closed[-1][0])

    h = [float(x[2]) for x in k30_closed]
    l = [float(x[3]) for x in k30_closed]
    c = [float(x[4]) for x in k30_closed]

    st_dir, atr = calc_supertrend(h, l, c, ST_PERIOD, ST_MULT)
    st_now, st_prev = st_dir[-1], st_dir[-2]
    atr_val = atr[-1]

    direction = "LONG" if h4_bull else "SHORT"
    radar_pct = 35 if ((h4_bull and st_now == 1) or (not h4_bull and st_now == -1)) else 20
    if h4_bull:
        radar_pct += 15

    action = "HOLD"
    if atr_val > 0 and last_signal_ts.get(f"E2_{symbol}") != candle_ts:
        if st_prev == -1 and st_now == 1 and h4_bull:
            action = "LONG"
            radar_pct = 95
        elif st_prev == 1 and st_now == -1 and (not h4_bull):
            action = "SHORT"
            radar_pct = 95

    risk_dist = atr_val * 3.0 if atr_val > 0 else live_price * 0.015
    st_tag = "BULL" if st_now == 1 else "BEAR"
    status = f"[E2:ST] 4H-{'BULL' if h4_bull else 'BEAR'} | 30m:{st_tag}"

    return {
        "symbol": symbol, "engine": "E2", "action": action, "direction": direction,
        "price": fmt_price(live_price), "radar_pct": min(99, radar_pct), "status": status,
        "sl_long": fmt_price(live_price - risk_dist), "sl_short": fmt_price(live_price + risk_dist),
        "risk_dist": risk_dist, "candle_ts": candle_ts, "st_dir": st_now,
    }


# =====================================================================
#  ENGINE 3: 5-ENGINE SMC + ICT V2 (ADDITIONAL — BTCUSDT, ETHUSDT)
# =====================================================================
def analyze_engine3_smc(symbol):
    k1h = get_klines(symbol, "1h", 220)
    k15 = get_klines(symbol, "15m", 60)
    k5 = get_klines(symbol, "5m", 30)
    if len(k1h) < 205 or len(k15) < 35 or len(k5) < 10:
        return None

    live_price = float(k5[-1][4])
    k5_closed = k5[:-1]
    candle_ts = int(k5_closed[-1][0])

    # Engine 1 (Market Structure Direction + ADX)
    h1_h = [float(x[2]) for x in k1h[:-1]]
    h1_l = [float(x[3]) for x in k1h[:-1]]
    h1_c = [float(x[4]) for x in k1h[:-1]]
    ema50 = calc_ema(h1_c, 50)[-1]
    ema200 = calc_ema(h1_c, 200)[-1]
    adx1h = calc_adx_series(h1_h, h1_l, h1_c, 14)[-1]

    trend = "WAIT"
    if adx1h >= 20.0:
        if h1_c[-1] > ema50 > ema200:
            trend = "BULL"
        elif h1_c[-1] < ema50 < ema200:
            trend = "BEAR"

    # Killzone Filter (London + NY: 07:00 - 20:00 UTC)
    hr = datetime.now(timezone.utc).hour
    in_kz = (7 <= hr <= 20)

    # Engine 2 & 3 (15m Liquidity Sweep + Mandatory True FVG)
    m15_o = [float(x[1]) for x in k15[:-1]]
    m15_h = [float(x[2]) for x in k15[:-1]]
    m15_l = [float(x[3]) for x in k15[:-1]]
    m15_c = [float(x[4]) for x in k15[:-1]]
    prev_high = max(m15_h[-27:-3])
    prev_low = min(m15_l[-27:-3])

    h1, h2, h3 = m15_h[-3], m15_h[-2], m15_h[-1]
    l1, l2, l3 = m15_l[-3], m15_l[-2], m15_l[-1]
    c3, o3 = m15_c[-1], m15_o[-1]

    bull_sweep = min(l1, l2, l3) < prev_low and c3 > prev_low and c3 > o3
    bull_fvg = l3 > h1
    bear_sweep = max(h1, h2, h3) > prev_high and c3 < prev_high and c3 < o3
    bear_fvg = h3 < l1

    # Engine 4 (5m Strong Confirmation Candle)
    o5, c5 = float(k5_closed[-1][1]), float(k5_closed[-1][4])
    po5, pc5 = float(k5_closed[-2][1]), float(k5_closed[-2][4])
    bull_confirm = c5 > o5 and c5 > max(po5, pc5)
    bear_confirm = c5 < o5 and c5 < min(po5, pc5)

    radar_pct = 20
    if in_kz: radar_pct += 15
    if trend != "WAIT": radar_pct += 20
    if (trend == "BULL" and bull_sweep) or (trend == "BEAR" and bear_sweep): radar_pct += 15
    if (trend == "BULL" and bull_fvg) or (trend == "BEAR" and bear_fvg): radar_pct += 15

    action = "HOLD"
    sl_long = live_price * 0.99
    sl_short = live_price * 1.01
    risk_dist = live_price * 0.01
    status = f"[E3:SMC] KZ:{'ON' if in_kz else 'OFF'} ADX:{adx1h:.0f}"

    if in_kz and last_signal_ts.get(f"E3_{symbol}") != candle_ts:
        if trend == "BULL" and bull_sweep and bull_fvg and bull_confirm:
            cand_sl = min(l1, l2, l3) * 0.999
            cand_rd = live_price - cand_sl
            if live_price * 0.002 < cand_rd < live_price * 0.035:
                action, sl_long, risk_dist, radar_pct = "LONG", cand_sl, cand_rd, 95
                status = "[E3:SMC] LONG SWEEP+FVG!"
        elif trend == "BEAR" and bear_sweep and bear_fvg and bear_confirm:
            cand_sl = max(h1, h2, h3) * 1.001
            cand_rd = cand_sl - live_price
            if live_price * 0.002 < cand_rd < live_price * 0.035:
                action, sl_short, risk_dist, radar_pct = "SHORT", cand_sl, cand_rd, 95
                status = "[E3:SMC] SHORT SWEEP+FVG!"

    direction = action if action in ("LONG", "SHORT") else ("LONG" if trend == "BULL" else ("SHORT" if trend == "BEAR" else "WAIT"))
    return {
        "symbol": symbol, "engine": "E3", "action": action, "direction": direction,
        "price": fmt_price(live_price), "radar_pct": min(99, radar_pct), "status": status,
        "sl_long": fmt_price(sl_long), "sl_short": fmt_price(sl_short),
        "risk_dist": risk_dist, "candle_ts": candle_ts, "st_dir": 0,
    }


def analyze_symbol(symbol):
    if symbol in ENGINE1_SYMBOLS:
        return analyze_engine1(symbol)
    return analyze_engine2(symbol)


def find_stale_trade_to_swap(now_ts):
    """Returns (symbol, reason) of a stuck/stale trade eligible for swap, or (None, None)."""
    for sym, t in open_trades.items():
        age_sec = now_ts - t.get("open_ts", now_ts)
        entry = t["entry"]
        live = t["live_price"]
        move_pct = ((live - entry) / entry * 100.0) if t["side"] == "LONG" else ((entry - live) / entry * 100.0)

        # Rule 1: Stuck in minor loss (-1.0% to -0.3%) for > 60 mins
        if age_sec >= STALE_LOSS_SEC and (-1.0 <= move_pct <= -0.3):
            return sym, f"TIME-STOP SWAP ({move_pct:.2f}% / {int(age_sec/60)}m)"
        # Rule 2: Stuck at Break-Even (-0.25% to +0.25%) for > 90 mins
        if age_sec >= STALE_BE_SEC and (-0.25 <= move_pct <= 0.25):
            return sym, f"BE-TIME SWAP ({move_pct:.2f}% / {int(age_sec/60)}m)"
    return None, None


def open_trade(sym, side, entry_price, sl_price, reason, risk_dist, engine="E1", custom_cap_pct=None, custom_tp=None):
    used_slots = {t["slot"] for t in open_trades.values()}
    slot = next((s for s in (1, 2) if s not in used_slots), 1)

    if risk_dist is None or risk_dist <= 0:
        risk_dist = abs(entry_price - sl_price)
    if risk_dist <= entry_price * 0.002:
        risk_dist = entry_price * 0.005
        sl_price = fmt_price(entry_price - risk_dist if side == "LONG" else entry_price + risk_dist)

    if custom_cap_pct is not None:
        tp_price = fmt_price(custom_tp) if custom_tp is not None else 0.0
        margin = round(equity * custom_cap_pct, 2)
        notional = margin * LEVERAGE
        trade_lev = LEVERAGE
    elif engine == "E3":
        # Engine 3 (SMC+ICT V2): 0.25% Risk, 1:2.5 RR, Leverage OFF (1x cap), max 48% margin
        tp_price = fmt_price(entry_price + risk_dist * E3_RR_RATIO if side == "LONG" else entry_price - risk_dist * E3_RR_RATIO)
        risk_usd = equity * E3_RISK_PCT
        stop_pct = risk_dist / entry_price
        notional = min(risk_usd / max(stop_pct, 0.002), equity * MAX_MARGIN_PCT)
        margin = round(notional, 2)
        trade_lev = 1
    else:
        # Engine 1 & Engine 2: Original sizing with 48% (~50%) margin cap
        tp_price = fmt_price(entry_price + risk_dist * RR_RATIO if side == "LONG" else entry_price - risk_dist * RR_RATIO) if engine == "E1" else 0.0
        risk_usd = equity * RISK_PER_TRADE_PCT
        stop_pct = risk_dist / entry_price
        notional = min(risk_usd / max(stop_pct, 0.002), equity * MAX_MARGIN_PCT * LEVERAGE)
        margin = round(notional / LEVERAGE, 2)
        trade_lev = LEVERAGE

    qty = round(notional / entry_price, 4)
    est_fee = round(notional * FEE_RATE_PER_SIDE * 2, 2)

    if bot_mode == "LIVE":
        place_coindcx_order(sym, side, qty, trade_lev)

    open_trades[sym] = {
        "slot": slot, "symbol": sym, "engine": engine, "side": side, "leverage": trade_lev,
        "entry": entry_price, "live_price": entry_price, "tp": tp_price, "sl": sl_price,
        "r_dist": risk_dist, "live_pnl": round(-est_fee, 2), "est_fee": est_fee,
        "breakeven_done": False, "margin": margin, "qty": qty, "reason": reason,
        "open_ts": time.time(),
    }
    save_state()
    tp_txt = f"TP: <b>${tp_price}</b>" if tp_price > 0 else "Exit: <b>SuperTrend Flip</b>"
    log(f"OPEN [{engine}] {side} {sym} @ ${entry_price} | Margin:${margin} | SL:${sl_price} | Lev:{trade_lev}x")
    send_telegram(
        f"🎯 <b>RBXAI v8.2 [{engine}] {side}</b>\n"
        f"Pair: <b>{sym}</b> ({trade_lev}x | Margin:${margin})\n"
        f"Setup: <b>{reason}</b>\nEntry: <b>${entry_price}</b>\n{tp_txt} | SL: <b>${sl_price}</b>"
    )


def close_trade(sym, exit_price, reason):
    global equity, consecutive_losses, pause_until_ts
    global wins_count, losses_count, gross_profit_sum, gross_loss_sum, peak_equity, max_drawdown_pct

    t = open_trades.pop(sym, None)
    if not t:
        return
    if bot_mode == "LIVE":
        opp_side = "SHORT" if t["side"] == "LONG" else "LONG"
        place_coindcx_order(sym, opp_side, t.get("qty", 0), t.get("leverage", LEVERAGE))

    net_pnl = round(t["live_pnl"], 2)
    equity = round(equity + net_pnl, 2)
    cooldown_until[sym] = time.time() + COOLDOWN_SECONDS  # 30m re-entry cooldown on all closes

    if net_pnl >= 0:
        wins_count += 1
        gross_profit_sum += net_pnl
        consecutive_losses = 0
    else:
        losses_count += 1
        gross_loss_sum += abs(net_pnl)
        if reason in ("SL HIT", "ST FLIP"):
            consecutive_losses += 1
            if consecutive_losses >= CONSEC_LOSS_LIMIT:
                pause_until_ts = time.time() + CONSEC_LOSS_PAUSE_SEC
                consecutive_losses = 0
                send_telegram("⏸️ <b>2 Consecutive Losses!</b> Bot paused for 2 hours.")

    if equity > peak_equity:
        peak_equity = equity
    if peak_equity > 0:
        dd = ((peak_equity - equity) / peak_equity) * 100.0
        if dd > max_drawdown_pct:
            max_drawdown_pct = dd

    pnl_sign = "+" if net_pnl >= 0 else "-"
    firebase_post("rbxai_bot/history", {
        "time": datetime.now().strftime("%H:%M"), "symbol": sym.replace("USDT", ""),
        "engine": t.get("engine", "E1"), "side": t["side"], "entry": t["entry"],
        "exit": exit_price, "pnl": net_pnl, "fee": t.get("est_fee", 0.0),
        "reason": reason, "setup": t.get("reason", ""),
    })
    save_state()
    log(f"CLOSE [{t.get('engine','E1')}] {t['side']} {sym} @ ${exit_price} | {reason} | Net PnL: {pnl_sign}${abs(net_pnl):.2f}")
    send_telegram(f"🔔 <b>TRADE CLOSED ({reason})</b>\n{sym} ({t['side']}) | Net PnL: <b>{pnl_sign}${abs(net_pnl):.2f}</b> | Bal: <b>${equity:.2f}</b>")


def manage_open_trade(sym, info):
    t = open_trades[sym]
    price = info["price"]
    entry = t["entry"]
    side = t["side"]
    engine = t.get("engine", "E1")
    t["live_price"] = price
    move_pct = (price - entry) / entry if side == "LONG" else (entry - price) / entry
    t["live_pnl"] = round((t.get("margin", 100.0) * t.get("leverage", LEVERAGE) * move_pct) - t.get("est_fee", 0.0), 2)

    if engine == "E2":
        st_dir = info.get("st_dir", 0)
        if (side == "LONG" and st_dir == -1) or (side == "SHORT" and st_dir == 1):
            close_trade(sym, price, "ST FLIP")
        return

    # Break-Even trigger: E3 uses 1.5R, E1 uses original 2.0R
    be_r = E3_BE_TRIGGER_R if engine == "E3" else BE_TRIGGER_R
    r_dist = t.get("r_dist", abs(entry - t["sl"]))
    if r_dist > 0 and not t.get("breakeven_done"):
        if (side == "LONG" and price >= entry + r_dist * be_r) or (side == "SHORT" and price <= entry - r_dist * be_r):
            t["sl"] = entry
            t["breakeven_done"] = True
            save_state()
            log(f"🔒 [{sym}] Hit {be_r}R! SL moved to Break-Even: {entry}")

    if side == "LONG":
        if t["tp"] > 0 and price >= t["tp"]:
            close_trade(sym, price, "TP HIT")
        elif price <= t["sl"]:
            close_trade(sym, price, "BE HIT" if t.get("breakeven_done") else "SL HIT")
    else:
        if t["tp"] > 0 and price <= t["tp"]:
            close_trade(sym, price, "TP HIT")
        elif price >= t["sl"]:
            close_trade(sym, price, "BE HIT" if t.get("breakeven_done") else "SL HIT")


def run_bot():
    global equity, bot_status, bot_mode, auto_pilot, current_day, daily_start_equity
    global LEVERAGE, consecutive_losses, pause_until_ts
    global wins_count, losses_count, gross_profit_sum, gross_loss_sum, peak_equity, max_drawdown_pct

    load_state()
    log("RBXAI v8.2 PRO (E1 S4+MACD | E2 SuperTrend | E3 SMC+ICT V2 | 50/50 Swap) Started!")
    send_telegram("🚀 <b>RBXAI v8.2 PRO Started!</b>\nE1: SUI, XRP\nE2: BTC, ETH, SOL, PAXG\nE3 (SMC+ICT V2): BTC, ETH\nMax 2 Trades (~50%/50%) | Smart Time-Stop Swap")

    while True:
        loop_start = time.time()
        try:
            today = datetime.now(timezone.utc).date().isoformat()
            if today != current_day:
                current_day = today
                daily_start_equity = equity
                save_state()

            settings = firebase_get("rbxai_bot/settings")
            if isinstance(settings, dict):
                bot_status = settings.get("status", bot_status)
                bot_mode = settings.get("mode", bot_mode)
                auto_pilot = bool(settings.get("auto_pilot", auto_pilot))
                if settings.get("leverage"):
                    try: LEVERAGE = int(settings.get("leverage"))
                    except Exception: pass
                if settings.get("panic_close"):
                    for sym in list(open_trades.keys()):
                        close_trade(sym, open_trades[sym]["live_price"], "PANIC CLOSE")
                    firebase_patch("rbxai_bot/settings", {"panic_close": False})
                if settings.get("reset_balance"):
                    open_trades.clear()
                    equity = START_EQUITY
                    daily_start_equity = START_EQUITY
                    cooldown_until.clear()
                    consecutive_losses = 0
                    pause_until_ts = 0.0
                    wins_count = 0
                    losses_count = 0
                    gross_profit_sum = 0.0
                    gross_loss_sum = 0.0
                    peak_equity = START_EQUITY
                    max_drawdown_pct = 0.0
                    save_state()
                    firebase_patch("rbxai_bot/settings", {"reset_balance": False})

            get_crypto_24h_changes_bulk()

            # Manual Popup Orders (supports cap_pct, sl_pct, tp_pct)
            manual = firebase_get("rbxai_bot/manual_order")
            if isinstance(manual, dict) and manual.get("status") == "PENDING":
                msym = manual.get("symbol", "BTCUSDT")
                if msym == "GOLD":
                    msym = "PAXGUSDT"
                mside = manual.get("side", "LONG")
                if msym not in open_trades and len(open_trades) < MAX_OPEN_TRADES:
                    minfo = analyze_symbol(msym)
                    if minfo:
                        if "cap_pct" in manual:
                            cp = float(manual.get("cap_pct", 50.0)) / 100.0
                            sp = float(manual.get("sl_pct", 1.5)) / 100.0
                            tp_r = float(manual.get("tp_pct", 3.5)) / 100.0
                            ep = minfo["price"]
                            rd = ep * sp
                            sl_p = fmt_price(ep - rd if mside == "LONG" else ep + rd)
                            tp_p = fmt_price(ep * (1 + tp_r) if mside == "LONG" else ep * (1 - tp_r))
                            open_trade(msym, mside, ep, sl_p, f"Manual ({int(cp*100)}% Cap)", rd, "MANUAL", custom_cap_pct=cp, custom_tp=tp_p)
                        else:
                            open_trade(msym, mside, minfo["price"], minfo["sl_long"] if mside == "LONG" else minfo["sl_short"], "Manual Order", minfo["risk_dist"], minfo["engine"])
                firebase_patch("rbxai_bot/manual_order", {"status": "DONE"})

            paused_daily = (daily_start_equity - equity) / max(daily_start_equity, 1.0) >= DAILY_MAX_LOSS_PCT
            paused_consec = time.time() < pause_until_ts
            radar_dict = {}
            top_coin, top_pct = "SUI", 0

            # 1. Scan Original E1 + E2 + Additional E3 SMC+ICT
            e12_results = {}
            e3_results = {}
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                f_e12 = {executor.submit(analyze_symbol, sym): sym for sym in ALL_SYMBOLS}
                f_e3 = {executor.submit(analyze_engine3_smc, sym): sym for sym in ENGINE3_SYMBOLS}
                for fut in as_completed(f_e12):
                    res = fut.result()
                    if res:
                        e12_results[res["symbol"]] = res
                for fut in as_completed(f_e3):
                    res = fut.result()
                    if res:
                        e3_results[res["symbol"]] = res

            with cache_lock:
                chg_snap = dict(CHANGE_CACHE)

            # 2. Build Radar Payload (Original pairs + E3 SMC cards)
            for sym, info in e12_results.items():
                chg = chg_snap.get(sym, 0.0)
                radar_dict[sym] = {
                    "pct": info["radar_pct"], "status": info["status"], "price": info["price"],
                    "dir": info["direction"], "type": "GOLD" if sym == "PAXGUSDT" else "CRYPTO",
                    "engine": info["engine"], "change_pct": chg,
                }
                if info["radar_pct"] > top_pct:
                    top_pct = info["radar_pct"]
                    top_coin = sym.replace("USDT", "")

            for sym, info in e3_results.items():
                chg = chg_snap.get(sym, 0.0)
                radar_dict[f"{sym}_SMC"] = {
                    "pct": info["radar_pct"], "status": info["status"], "price": info["price"],
                    "dir": info["direction"], "type": "CRYPTO",
                    "engine": "E3", "change_pct": chg,
                }

            # 3. Manage Active Open Trades (SL / TP / BE / ST Flip)
            for sym in list(open_trades.keys()):
                if sym in e12_results:
                    manage_open_trade(sym, e12_results[sym])

            # 4. Auto-Pilot Entries — Priority: E3 (SMC+ICT) -> E1 (S4+MACD) -> E2 (SuperTrend)
            if not paused_daily and not paused_consec and bot_status == "ACTIVE" and auto_pilot:
                now_ts = time.time()
                candidates = []
                for sym in ENGINE3_SYMBOLS:
                    if sym in e3_results: candidates.append(e3_results[sym])
                for sym in ENGINE1_SYMBOLS:
                    if sym in e12_results: candidates.append(e12_results[sym])
                for sym in ENGINE2_SYMBOLS:
                    if sym in e12_results: candidates.append(e12_results[sym])

                for info in candidates:
                    sym = info["symbol"]
                    eng = info["engine"]
                    if info["radar_pct"] < 95 or info["action"] not in ("LONG", "SHORT"):
                        continue
                    if sym in open_trades:
                        continue  # RULE: No duplicate pair across ANY engine
                    if now_ts < cooldown_until.get(sym, 0):
                        continue  # RULE: 30m re-entry cooldown

                    # RULE: Max 2 trades (~50% + ~50%); only swap if a trade is STALE/DEAD
                    if len(open_trades) >= MAX_OPEN_TRADES:
                        stale_sym, swap_reason = find_stale_trade_to_swap(now_ts)
                        if stale_sym:
                            close_trade(stale_sym, open_trades[stale_sym]["live_price"], swap_reason)
                        else:
                            continue

                    last_signal_ts[f"{eng}_{sym}"] = info["candle_ts"]
                    sl = info["sl_long"] if info["action"] == "LONG" else info["sl_short"]
                    open_trade(sym, info["action"], info["price"], sl, info["status"], info["risk_dist"], eng)

            open_pnl = sum(t["live_pnl"] for t in open_trades.values())
            live_equity = round(equity + open_pnl, 2)
            total_pnl = round(live_equity - START_EQUITY, 2)
            pnl_str = f"-${abs(total_pnl):.2f}" if total_pnl < 0 else f"+${total_pnl:.2f}"
            total_trades = wins_count + losses_count
            win_rate = round((wins_count / total_trades) * 100, 1) if total_trades > 0 else 0.0
            profit_factor = round(gross_profit_sum / gross_loss_sum, 2) if gross_loss_sum > 0 else round(gross_profit_sum, 2)

            active_text = f"{len(open_trades)} / {MAX_OPEN_TRADES} ACTIVE" if open_trades else ("DAILY LOSS PAUSE" if paused_daily else ("CONSEC LOSS REST" if paused_consec else "SCANNING v8.2 (E1+E2+E3)..."))
            scan_time = round(time.time() - loop_start, 2)

            firebase_patch("rbxai_bot/stats", {
                "balance": f"${live_equity:.2f}", "pnl": pnl_str, "active_trade": active_text,
                "active_trades": list(open_trades.values()), "radar": radar_dict,
                "win_rate": f"{win_rate}%", "profit_factor": profit_factor,
                "max_drawdown": f"{round(max_drawdown_pct, 2)}%", "wins": wins_count, "losses": losses_count,
                "scan_time_sec": scan_time,
                "last_log": f"[{bot_mode}] v8.2 E1+E2+E3 | {scan_time}s | Top:{top_coin} {top_pct}%",
            })
            log(f"[{bot_mode}] v8.2 ({scan_time}s) | Top:{top_coin} {top_pct}% | Open:{len(open_trades)}/{MAX_OPEN_TRADES} | Bal:${live_equity:.2f}")
        except Exception as e:
            log(f"Loop error recovered: {e}")

        time.sleep(CHECK_INTERVAL_SEC)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RBXAI v8.2 PRO (E1 S4+MACD | E2 4H+30m ST | E3 SMC+ICT V2) Running!")

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    threading.Thread(target=lambda: HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), HealthHandler).serve_forever(), daemon=True).start()
    run_bot()

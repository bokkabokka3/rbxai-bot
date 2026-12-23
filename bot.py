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
#   RBXAI v8.0 PRO — DUAL-ENGINE ARCHITECTURE
#   Engine 1 (5m S4+MACD | 3.5R TP | BE@2.0R): SUIUSDT, XRPUSDT
#   Engine 2 (4H EMA200 + 30m SuperTrend): BTCUSDT, ETHUSDT, SOLUSDT, PAXGUSDT
# =====================================================================
ENGINE1_SYMBOLS = ["SUIUSDT", "XRPUSDT"]
ENGINE2_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "PAXGUSDT"]  # PAXG = Gold
ALL_SYMBOLS = ENGINE1_SYMBOLS + ENGINE2_SYMBOLS

START_EQUITY = 1000.0
LEVERAGE = 5
RISK_PER_TRADE_PCT = 0.010   # 1.0% risk per trade
MAX_MARGIN_PCT = 0.50
FEE_RATE_PER_SIDE = 0.0005
DAILY_MAX_LOSS_PCT = 0.03
COOLDOWN_SECONDS = 1800
CONSEC_LOSS_LIMIT = 2
CONSEC_LOSS_PAUSE_SEC = 7200
MAX_OPEN_TRADES = 2
CHECK_INTERVAL_SEC = 5
MAX_WORKERS = 4

# Engine 1 Parameters (S4 + MACD Turning)
RSI_BUY = 35.0
RSI_SELL = 65.0
MIN_ADX = 20.0
ATR_MULT = 3.0
RR_RATIO = 3.5
BE_TRIGGER_R = 2.0

# Engine 2 Parameters (4H EMA200 + 30m SuperTrend)
ST_PERIOD = 10
ST_MULT = 3.0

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
    ttl = 900 if interval == "4h" else (300 if interval == "1h" else (60 if interval == "30m" else 0))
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
    if adx_val >= MIN_ADX and atr_val > 0 and last_signal_ts.get(symbol) != candle_ts:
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
    if atr_val > 0 and last_signal_ts.get(symbol) != candle_ts:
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


def analyze_symbol(symbol):
    if symbol in ENGINE1_SYMBOLS:
        return analyze_engine1(symbol)
    return analyze_engine2(symbol)


def open_trade(sym, side, entry_price, sl_price, reason, risk_dist, engine="E1"):
    used_slots = {t["slot"] for t in open_trades.values()}
    slot = 1 if 1 not in used_slots else 2
    if risk_dist is None or risk_dist <= 0:
        risk_dist = abs(entry_price - sl_price)
    if risk_dist <= entry_price * 0.002:
        risk_dist = entry_price * 0.005
        sl_price = fmt_price(entry_price - risk_dist if side == "LONG" else entry_price + risk_dist)

    tp_price = fmt_price(entry_price + risk_dist * RR_RATIO if side == "LONG" else entry_price - risk_dist * RR_RATIO) if engine == "E1" else 0.0
    risk_usd = equity * RISK_PER_TRADE_PCT
    stop_pct = risk_dist / entry_price
    notional = min(risk_usd / max(stop_pct, 0.002), equity * MAX_MARGIN_PCT * LEVERAGE)
    margin = round(notional / LEVERAGE, 2)
    qty = round(notional / entry_price, 4)
    est_fee = round(notional * FEE_RATE_PER_SIDE * 2, 2)

    if bot_mode == "LIVE":
        place_coindcx_order(sym, side, qty, LEVERAGE)

    open_trades[sym] = {
        "slot": slot, "symbol": sym, "engine": engine, "side": side, "leverage": LEVERAGE,
        "entry": entry_price, "live_price": entry_price, "tp": tp_price, "sl": sl_price,
        "r_dist": risk_dist, "live_pnl": round(-est_fee, 2), "est_fee": est_fee,
        "breakeven_done": False, "margin": margin, "qty": qty, "reason": reason,
    }
    save_state()
    tp_txt = f"TP({RR_RATIO}R): <b>${tp_price}</b>" if engine == "E1" else "Exit: <b>SuperTrend Flip</b>"
    log(f"OPEN [{engine}] {side} {sym} @ ${entry_price} | SL:${sl_price}")
    send_telegram(
        f"🎯 <b>RBXAI v8.0 [{engine}] {side}</b>\n"
        f"Pair: <b>{sym}</b> ({LEVERAGE}x | Risk:{RISK_PER_TRADE_PCT*100:.1f}%)\n"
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
    if net_pnl >= 0:
        wins_count += 1
        gross_profit_sum += net_pnl
        consecutive_losses = 0
    else:
        losses_count += 1
        gross_loss_sum += abs(net_pnl)
        if reason in ("SL HIT", "ST FLIP"):
            consecutive_losses += 1
            cooldown_until[sym] = time.time() + COOLDOWN_SECONDS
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

    # Engine 1: Break-Even trigger at 2.0R + Fixed TP/SL
    r_dist = t.get("r_dist", abs(entry - t["sl"]))
    if r_dist > 0 and not t.get("breakeven_done"):
        if (side == "LONG" and price >= entry + r_dist * BE_TRIGGER_R) or (side == "SHORT" and price <= entry - r_dist * BE_TRIGGER_R):
            t["sl"] = entry
            t["breakeven_done"] = True
            save_state()
            log(f"🔒 [{sym}] Hit {BE_TRIGGER_R}R! SL moved to Break-Even: {entry}")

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
    log("RBXAI v8.0 PRO (Dual-Engine: E1 S4+MACD | E2 4H+30m SuperTrend) Started!")
    send_telegram("🚀 <b>RBXAI v8.0 PRO Started!</b>\nE1: SUI, XRP (S4+MACD)\nE2: BTC, ETH, SOL, PAXG (4H+30m ST)")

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

            manual = firebase_get("rbxai_bot/manual_order")
            if isinstance(manual, dict) and manual.get("status") == "PENDING":
                msym = manual.get("symbol", "BTCUSDT")
                mside = manual.get("side", "LONG")
                if msym not in open_trades and len(open_trades) < MAX_OPEN_TRADES:
                    minfo = analyze_symbol(msym)
                    if minfo:
                        open_trade(msym, mside, minfo["price"], minfo["sl_long"] if mside == "LONG" else minfo["sl_short"], "Manual Order", minfo["risk_dist"], minfo["engine"])
                firebase_patch("rbxai_bot/manual_order", {"status": "DONE"})

            paused_daily = (daily_start_equity - equity) / max(daily_start_equity, 1.0) >= DAILY_MAX_LOSS_PCT
            paused_consec = time.time() < pause_until_ts
            radar_dict = {}
            top_coin, top_pct = "SUI", 0

            results = []
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = [executor.submit(analyze_symbol, sym) for sym in ALL_SYMBOLS]
                for fut in as_completed(futures):
                    res = fut.result()
                    if res:
                        results.append(res)

            with cache_lock:
                chg_snap = dict(CHANGE_CACHE)

            for info in results:
                sym = info["symbol"]
                chg = chg_snap.get(sym, 0.0)
                radar_dict[sym] = {
                    "pct": info["radar_pct"], "status": info["status"], "price": info["price"],
                    "dir": info["direction"], "type": "GOLD" if sym == "PAXGUSDT" else "CRYPTO",
                    "engine": info["engine"], "change_pct": chg,
                }
                if info["radar_pct"] > top_pct:
                    top_pct = info["radar_pct"]
                    top_coin = sym.replace("USDT", "")

                if sym in open_trades:
                    manage_open_trade(sym, info)
                elif (
                    not paused_daily and not paused_consec and bot_status == "ACTIVE" and auto_pilot
                    and len(open_trades) < MAX_OPEN_TRADES and time.time() >= cooldown_until.get(sym, 0)
                ):
                    if info["action"] in ("LONG", "SHORT"):
                        last_signal_ts[sym] = info["candle_ts"]
                        sl = info["sl_long"] if info["action"] == "LONG" else info["sl_short"]
                        open_trade(sym, info["action"], info["price"], sl, info["status"], info["risk_dist"], info["engine"])

            open_pnl = sum(t["live_pnl"] for t in open_trades.values())
            live_equity = round(equity + open_pnl, 2)
            total_pnl = round(live_equity - START_EQUITY, 2)
            pnl_str = f"-${abs(total_pnl):.2f}" if total_pnl < 0 else f"+${total_pnl:.2f}"
            total_trades = wins_count + losses_count
            win_rate = round((wins_count / total_trades) * 100, 1) if total_trades > 0 else 0.0
            profit_factor = round(gross_profit_sum / gross_loss_sum, 2) if gross_loss_sum > 0 else round(gross_profit_sum, 2)

            active_text = f"{len(open_trades)} / 2 ACTIVE" if open_trades else ("DAILY LOSS PAUSE" if paused_daily else ("CONSEC LOSS REST" if paused_consec else "SCANNING v8.0 (E1+E2)..."))
            scan_time = round(time.time() - loop_start, 2)

            firebase_patch("rbxai_bot/stats", {
                "balance": f"${live_equity:.2f}", "pnl": pnl_str, "active_trade": active_text,
                "active_trades": list(open_trades.values()), "radar": radar_dict,
                "win_rate": f"{win_rate}%", "profit_factor": profit_factor,
                "max_drawdown": f"{round(max_drawdown_pct, 2)}%", "wins": wins_count, "losses": losses_count,
                "scan_time_sec": scan_time,
                "last_log": f"[{bot_mode}] v8.0 E1+E2 | {scan_time}s | Top:{top_coin} {top_pct}%",
            })
            log(f"[{bot_mode}] v8.0 ({scan_time}s) | Top:{top_coin} {top_pct}% | Open:{len(open_trades)}/2 | Bal:${live_equity:.2f}")
        except Exception as e:
            log(f"Loop error recovered: {e}")

        time.sleep(CHECK_INTERVAL_SEC)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RBXAI v8.0 PRO (Dual-Engine: E1 S4+MACD | E2 4H+30m ST) Running!")

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    threading.Thread(target=lambda: HTTPServer(("0.0.0.0", int(os.environ.get("PORT", 10000))), HealthHandler).serve_forever(), daemon=True).start()
    run_bot()

import os
import time
import hmac
import hashlib
import json
import threading
import requests
import yfinance as yf
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# =====================================================================
#   RBXAI v6.3 PRO — PARALLEL + PERSISTENCE + 1H FILTER + RISK MGMT
# =====================================================================
CRYPTO_SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "SUIUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT", "AVAXUSDT"
]
COMMODITY_SYMBOLS = {
    "GOLD": "GC=F",
    "SILVER": "SI=F",
    "CRUDEOIL": "CL=F"
}

START_EQUITY = 1000.0
LEVERAGE = 5                  # Safer default (5x instead of 15x)
RISK_PER_TRADE_PCT = 0.015    # Risk 1.5% of equity per trade
MAX_MARGIN_PCT = 0.50         # Max 50% of equity as margin
MIN_RADAR_ENTRY = 80          # Higher confidence filter
FEE_RATE_PER_SIDE = 0.0005    # ~0.05% per side (~0.1% round-trip)
DAILY_MAX_LOSS_PCT = 0.03
COOLDOWN_SECONDS = 1800       # 30m per-symbol cooldown after SL
CONSEC_LOSS_LIMIT = 2         # 2 consecutive SL hits -> pause
CONSEC_LOSS_PAUSE_SEC = 7200  # 2 hours rest
MAX_OPEN_TRADES = 2
CHECK_INTERVAL_SEC = 5        # Faster loop with parallel scanning
MAX_WORKERS = 6

FIREBASE_URL = os.environ.get("FIREBASE_URL", "https://rbxai-crypto-default-rtdb.firebaseio.com")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

COINDCX_API_KEY = os.environ.get("COINDCX_API_KEY", "")
COINDCX_API_SECRET = os.environ.get("COINDCX_API_SECRET", "")
COINDCX_MARGIN_CURRENCY = "INR"

NEWS_CACHE = {}
NEWS_CACHE_TTL = 600      # 10 minutes
CHANGE_CACHE = {}
CHANGE_CACHE_TTL = 300    # 5 minutes

BULL_WORDS = {"surge", "rally", "soar", "bullish", "etf", "approval", "cut", "record", "gain", "jump", "high", "buy", "boost"}
BEAR_WORDS = {"crash", "plunge", "drop", "bearish", "hack", "exploit", "sec", "lawsuit", "ban", "dump", "slump", "fall", "low", "war", "tariff"}

# Persistent state variables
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
state_lock = threading.Lock()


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
    except Exception as e:
        log(f"Telegram error: {e}")


def firebase_get(path):
    try:
        r = requests.get(f"{FIREBASE_URL}/{path}.json", timeout=5)
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def firebase_patch(path, data):
    try:
        requests.patch(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
    except Exception:
        pass


def firebase_put(path, data):
    try:
        requests.put(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
    except Exception:
        pass


def firebase_post(path, data):
    try:
        requests.post(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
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
        log(f"Loaded state from Firebase | Bal: ${equity:.2f} | Open: {len(open_trades)} | W/L: {wins_count}/{losses_count}")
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
        log("CoinDCX API Keys missing in Render Environment.")
        return None
    if symbol in COMMODITY_SYMBOLS:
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
    signature = hmac.new(
        bytes(COINDCX_API_SECRET, encoding="utf-8"),
        json_body.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    headers = {
        "Content-Type": "application/json",
        "X-AUTH-APIKEY": COINDCX_API_KEY,
        "X-AUTH-SIGNATURE": signature
    }

    try:
        res = requests.post(url, data=json_body, headers=headers, timeout=10)
        log(f"CoinDCX Order ({pair} {cdx_side}): {res.status_code} | {res.text}")
        return res.json()
    except Exception as e:
        log(f"CoinDCX API Error: {e}")
        return None


def get_klines(symbol, interval="5m", limit=220):
    url = f"https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    try:
        res = requests.get(url, timeout=6)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
    return []


def get_commodity_klines(ticker, interval="5m", period="5d"):
    try:
        df = yf.download(ticker, interval=interval, period=period, progress=False, timeout=5)
        if df is None or df.empty:
            return []
        klines = []
        for idx, row in df.tail(220).iterrows():
            o = float(row["Open"].iloc[0] if hasattr(row["Open"], "iloc") else row["Open"])
            h = float(row["High"].iloc[0] if hasattr(row["High"], "iloc") else row["High"])
            l = float(row["Low"].iloc[0] if hasattr(row["Low"], "iloc") else row["Low"])
            c = float(row["Close"].iloc[0] if hasattr(row["Close"], "iloc") else row["Close"])
            v = float(row["Volume"].iloc[0] if hasattr(row["Volume"], "iloc") else row["Volume"])
            klines.append([0, o, h, l, c, v])
        return klines
    except Exception:
        return []


def get_24h_change(symbol, is_commodity=False):
    now = time.time()
    cached = CHANGE_CACHE.get(symbol)
    if cached and (now - cached["ts"] < CHANGE_CACHE_TTL):
        return cached["val"]

    val = 0.0
    try:
        if is_commodity:
            ticker = COMMODITY_SYMBOLS[symbol]
            df = yf.download(ticker, interval="1d", period="5d", progress=False, timeout=5)
            if df is not None and len(df) >= 2:
                prev_c = float(df["Close"].iloc[-2].iloc[0] if hasattr(df["Close"].iloc[-2], "iloc") else df["Close"].iloc[-2])
                curr_c = float(df["Close"].iloc[-1].iloc[0] if hasattr(df["Close"].iloc[-1], "iloc") else df["Close"].iloc[-1])
                val = round(((curr_c - prev_c) / prev_c) * 100, 2)
        else:
            url = f"https://data-api.binance.vision/api/v3/ticker/24hr?symbol={symbol}"
            res = requests.get(url, timeout=4)
            if res.status_code == 200:
                val = round(float(res.json().get("priceChangePercent", 0)), 2)
    except Exception:
        pass

    CHANGE_CACHE[symbol] = {"ts": now, "val": val}
    return val


def get_news_sentiment(symbol, is_commodity=False):
    now = time.time()
    cached = NEWS_CACHE.get(symbol)
    if cached and (now - cached["ts"] < NEWS_CACHE_TTL):
        return cached["data"]

    try:
        ticker_sym = COMMODITY_SYMBOLS[symbol] if is_commodity else symbol.replace("USDT", "-USD")
        items = yf.Ticker(ticker_sym).news or []
        score = 0
        latest_title = "No major news"
        for item in items[:5]:
            title = item.get("title") or item.get("content", {}).get("title", "")
            if latest_title == "No major news" and title:
                latest_title = title[:65]
            words = set(title.lower().replace(",", "").replace(".", "").split())
            score += len(words & BULL_WORDS) - len(words & BEAR_WORDS)

        bias = "BULLISH" if score >= 2 else ("BEARISH" if score <= -2 else "NEUTRAL")
        data = {"bias": bias, "score": score, "headline": latest_title}
    except Exception:
        data = {"bias": "NEUTRAL", "score": 0, "headline": "News unavailable"}

    NEWS_CACHE[symbol] = {"ts": now, "data": data}
    return data


def calc_ema(values, period):
    k = 2 / (period + 1)
    ema = values[0]
    out = [ema]
    for v in values[1:]:
        ema = v * k + ema * (1 - k)
        out.append(ema)
    return out


def calc_rsi(closes, period=14):
    if len(closes) < period + 2:
        return 50.0
    gains, losses = [], []
    for i in range(-period, 0):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains.append(diff)
            losses.append(0.0)
        else:
            gains.append(0.0)
            losses.append(abs(diff))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def fmt_price(p):
    if p >= 1000:
        return round(p, 2)
    elif p >= 10:
        return round(p, 3)
    return round(p, 4)


def is_kill_zone():
    utc_hour = datetime.now(timezone.utc).hour
    return (7 <= utc_hour < 11) or (12 <= utc_hour < 16)


def get_btc_guard_bias():
    k = get_klines("BTCUSDT", "5m", 10)
    if len(k) < 5:
        return "NEUTRAL"
    c_now = float(k[-1][4])
    c_prev = float(k[-4][4])
    pct_move = (c_now - c_prev) / c_prev
    if pct_move <= -0.006:
        return "BEAR_DUMP"
    if pct_move >= 0.006:
        return "BULL_PUMP"
    return "NEUTRAL"


def detect_smc_fvg(h, l, c, i):
    bull_fvg, bear_fvg = False, False
    for k in range(max(2, i - 5), i + 1):
        if l[k] > h[k - 2] and c[k - 1] > h[k - 2]:
            bull_fvg = True
        if h[k] < l[k - 2] and c[k - 1] < l[k - 2]:
            bear_fvg = True
    return bull_fvg, bear_fvg


def detect_order_block(o, h, l, c, i):
    price = c[i]
    near_bull_ob, near_bear_ob = False, False
    for k in range(i - 2, max(2, i - 18), -1):
        if c[k] < o[k] and c[k + 1] > h[k]:
            if l[k] * 0.998 <= price <= h[k] * 1.004:
                near_bull_ob = True
        if c[k] > o[k] and c[k + 1] < l[k]:
            if l[k] * 0.996 <= price <= h[k] * 1.002:
                near_bear_ob = True
    return near_bull_ob, near_bear_ob


def analyze_smc_pro(symbol, btc_bias, in_kz, is_commodity=False):
    if is_commodity:
        ticker = COMMODITY_SYMBOLS[symbol]
        k1h = get_commodity_klines(ticker, "1h", "1mo")
        k15 = get_commodity_klines(ticker, "15m", "10d")
        k5 = get_commodity_klines(ticker, "5m", "5d")
    else:
        k1h = get_klines(symbol, "1h", 210)
        k15 = get_klines(symbol, "15m", 220)
        k5 = get_klines(symbol, "5m", 220)

    if len(k15) < 50 or len(k5) < 50:
        return None

    # 1H EMA 200 Trend Filter
    htf_1h_trend = "NEUTRAL"
    if len(k1h) >= 50:
        c1h = [float(x[4]) for x in k1h]
        ema_len_1h = min(200, len(c1h) - 1)
        ema200_1h = calc_ema(c1h, ema_len_1h)
        htf_1h_trend = "BULL" if c1h[-1] > ema200_1h[-1] else "BEAR"

    h15 = [float(x[2]) for x in k15]
    l15 = [float(x[3]) for x in k15]
    c15 = [float(x[4]) for x in k15]
    ema_len = min(200, len(c15) - 1)
    ema200_15 = calc_ema(c15, ema_len)

    htf_high = max(h15[-22:-2])
    htf_low = min(l15[-22:-2])
    eq_50 = (htf_high + htf_low) / 2.0

    htf_bull = c15[-1] > ema200_15[-1]
    htf_bear = c15[-1] < ema200_15[-1]

    bull_bos = htf_bull and (c15[-1] > htf_high or c15[-2] > htf_high)
    bear_bos = htf_bear and (c15[-1] < htf_low or c15[-2] < htf_low)

    bull_choch = (not htf_bull) and c15[-1] > max(h15[-12:-2])
    bear_choch = (not htf_bear) and c15[-1] < min(l15[-12:-2])

    o5 = [float(x[1]) for x in k5]
    h5 = [float(x[2]) for x in k5]
    l5 = [float(x[3]) for x in k5]
    c5 = [float(x[4]) for x in k5]
    v5 = [float(x[5]) if len(x) > 5 else 0.0 for x in k5]

    i = len(c5) - 1
    price = c5[i]
    rsi_val = calc_rsi(c5, 14)

    # Volatility / Chasing Guard
    ranges = [h5[idx] - l5[idx] for idx in range(max(0, i - 20), i)]
    avg_range = sum(ranges) / max(1, len(ranges))
    curr_range = h5[i] - l5[i]
    chasing_spike = (avg_range > 0) and (curr_range > avg_range * 2.5)

    avg_vol = sum(v5[max(0, i - 20):i]) / max(1, min(20, i))
    vol_spike = (avg_vol > 0) and (v5[i] >= avg_vol * 1.15 or v5[i - 1] >= avg_vol * 1.15)

    swing_low_5 = min(l5[i - 16 : i - 1])
    swing_high_5 = max(h5[i - 16 : i - 1])

    bull_sweep = (l5[i] < swing_low_5 and c5[i] > swing_low_5) or (l5[i - 1] < swing_low_5 and c5[i - 1] > swing_low_5)
    bear_sweep = (h5[i] > swing_high_5 and c5[i] < swing_high_5) or (h5[i - 1] > swing_high_5 and c5[i - 1] < swing_high_5)

    bull_fvg, bear_fvg = detect_smc_fvg(h5, l5, c5, i)
    near_bull_ob, near_bear_ob = detect_order_block(o5, h5, l5, c5, i)

    in_discount = price <= eq_50
    in_premium = price >= eq_50

    radar_pct = 10
    status = "Scanning SMC..."
    direction = "WAIT"
    tags = []

    if htf_bull or bull_bos or bull_choch:
        direction = "LONG"
        if htf_bull:
            radar_pct += 10
        if htf_1h_trend == "BULL":
            radar_pct += 10
            tags.append("1H-BULL")
        if bull_bos:
            radar_pct += 18
            tags.append("BOS")
        if bull_choch:
            radar_pct += 18
            tags.append("CHoCH")
        if bull_sweep:
            radar_pct += 22
            tags.append("SWEEP")
        if bull_fvg:
            radar_pct += 10
            tags.append("FVG")
        if near_bull_ob:
            radar_pct += 12
            tags.append("OB")
        if in_discount:
            radar_pct += 8
            tags.append("DISC")
        if in_kz:
            radar_pct += 5
            tags.append("KZ")
        if vol_spike:
            radar_pct += 5
            tags.append("VOL")
        if rsi_val >= 72:
            radar_pct -= 12
            tags.append("RSI-OB")
        status = "SMC " + "+".join(tags[:3]) if tags else "15m Bull Bias"

    elif htf_bear or bear_bos or bear_choch:
        direction = "SHORT"
        if htf_bear:
            radar_pct += 10
        if htf_1h_trend == "BEAR":
            radar_pct += 10
            tags.append("1H-BEAR")
        if bear_bos:
            radar_pct += 18
            tags.append("BOS")
        if bear_choch:
            radar_pct += 18
            tags.append("CHoCH")
        if bear_sweep:
            radar_pct += 22
            tags.append("SWEEP")
        if bear_fvg:
            radar_pct += 10
            tags.append("FVG")
        if near_bear_ob:
            radar_pct += 12
            tags.append("OB")
        if in_premium:
            radar_pct += 8
            tags.append("PREM")
        if in_kz:
            radar_pct += 5
            tags.append("KZ")
        if vol_spike:
            radar_pct += 5
            tags.append("VOL")
        if rsi_val <= 28:
            radar_pct -= 12
            tags.append("RSI-OS")
        status = "SMC " + "+".join(tags[:3]) if tags else "15m Bear Bias"

    # 1H Trend Alignment Filter
    htf_blocked = (
        (direction == "LONG" and htf_1h_trend == "BEAR") or
        (direction == "SHORT" and htf_1h_trend == "BULL")
    )

    btc_blocked = (not is_commodity) and (
        (symbol != "BTCUSDT" and direction == "LONG" and btc_bias == "BEAR_DUMP") or
        (symbol != "BTCUSDT" and direction == "SHORT" and btc_bias == "BULL_PUMP")
    )

    if btc_blocked:
        radar_pct = min(radar_pct, 45)
        status = "BTC Guard Block"
    elif chasing_spike:
        radar_pct = min(radar_pct, 55)
        status = "Spike Guard"
    elif htf_blocked:
        radar_pct = min(radar_pct, 60)
        status = f"1H {htf_1h_trend} Block"

    radar_pct = max(10, min(99, radar_pct))

    valid_zone = (direction == "LONG" and (in_discount or bull_choch)) or (direction == "SHORT" and (in_premium or bear_choch))
    action = direction if (
        radar_pct >= MIN_RADAR_ENTRY
        and len(tags) >= 2
        and valid_zone
        and not btc_blocked
        and not htf_blocked
        and not chasing_spike
    ) else "HOLD"

    sl_long = min(l5[i - 3 : i + 1])
    if sl_long >= price:
        sl_long = price * 0.992
    sl_short = max(h5[i - 3 : i + 1])
    if sl_short <= price:
        sl_short = price * 1.008

    return {
        "symbol": symbol,
        "action": action,
        "direction": direction,
        "price": fmt_price(price),
        "radar_pct": radar_pct,
        "status": f"{status} | RSI:{int(rsi_val)}",
        "sl_long": fmt_price(sl_long),
        "sl_short": fmt_price(sl_short),
        "is_commodity": is_commodity,
    }


def scan_single_asset(sym, is_comm, btc_bias, in_kz):
    info = analyze_smc_pro(sym, btc_bias, in_kz, is_commodity=is_comm)
    if not info:
        return None
    news = get_news_sentiment(sym, is_commodity=is_comm)
    chg = get_24h_change(sym, is_commodity=is_comm)
    return sym, is_comm, info, news, chg


def open_trade(sym, side, entry_price, sl_price, reason="SMC Setup"):
    used_slots = {t["slot"] for t in open_trades.values()}
    slot = 1 if 1 not in used_slots else 2
    risk_dist = abs(entry_price - sl_price)
    if risk_dist <= entry_price * 0.002:
        risk_dist = entry_price * 0.005
        sl_price = fmt_price(entry_price - risk_dist if side == "LONG" else entry_price + risk_dist)
    tp_price = fmt_price(entry_price + risk_dist * 2.0 if side == "LONG" else entry_price - risk_dist * 2.0)

    # Dynamic Position Sizing (Risk 1.5% of equity per trade)
    risk_usd = equity * RISK_PER_TRADE_PCT
    stop_pct = risk_dist / entry_price
    notional = min(risk_usd / max(stop_pct, 0.002), equity * MAX_MARGIN_PCT * LEVERAGE)
    margin = round(notional / LEVERAGE, 2)
    qty = round(notional / entry_price, 4)
    est_fee = round(notional * FEE_RATE_PER_SIDE * 2, 2)

    if bot_mode == "LIVE" and sym not in COMMODITY_SYMBOLS:
        place_coindcx_order(sym, side, qty, LEVERAGE)

    open_trades[sym] = {
        "slot": slot,
        "symbol": sym,
        "side": side,
        "leverage": LEVERAGE,
        "entry": entry_price,
        "live_price": entry_price,
        "tp": tp_price,
        "sl": sl_price,
        "live_pnl": round(-est_fee, 2),
        "est_fee": est_fee,
        "breakeven_done": False,
        "trail_done": False,
        "margin": margin,
        "qty": qty,
        "reason": reason,
    }
    save_state()
    log(f"OPEN [{bot_mode}] {side} {sym} @ ${entry_price} | Lev:{LEVERAGE}x | Margin:${margin} | TP:${tp_price} | SL:${sl_price} | Fee:~${est_fee}")
    send_telegram(
        f"🧠 <b>SMC v6.3 PRO [{bot_mode}] {side}</b>\n"
        f"Pair: <b>{sym}</b> ({LEVERAGE}x | Risk:1.5%)\n"
        f"Setup: <b>{reason}</b>\n"
        f"Entry: <b>${entry_price}</b>\n"
        f"TP (1:2): <b>${tp_price}</b>\n"
        f"SL: <b>${sl_price}</b>\n"
        f"Est. Fee: <b>~${est_fee}</b>"
    )


def close_trade(sym, exit_price, reason):
    global equity, consecutive_losses, pause_until_ts
    global wins_count, losses_count, gross_profit_sum, gross_loss_sum
    global peak_equity, max_drawdown_pct

    t = open_trades.pop(sym, None)
    if not t:
        return

    if bot_mode == "LIVE" and sym not in COMMODITY_SYMBOLS:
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
        if reason == "SL HIT":
            consecutive_losses += 1
            cooldown_until[sym] = time.time() + COOLDOWN_SECONDS
            if consecutive_losses >= CONSEC_LOSS_LIMIT:
                pause_until_ts = time.time() + CONSEC_LOSS_PAUSE_SEC
                consecutive_losses = 0
                log(f"⏸️ CONSECUTIVE LOSS PAUSE: Bot resting for 2 hours.")
                send_telegram("⏸️ <b>2 Consecutive SL Hits!</b>\nBot paused for <b>2 hours</b> to protect capital.")

    if equity > peak_equity:
        peak_equity = equity
    if peak_equity > 0:
        dd = ((peak_equity - equity) / peak_equity) * 100.0
        if dd > max_drawdown_pct:
            max_drawdown_pct = dd

    pnl_sign = "+" if net_pnl >= 0 else "-"
    firebase_post("rbxai_bot/history", {
        "time": datetime.now().strftime("%H:%M"),
        "symbol": sym.replace("USDT", ""),
        "side": t["side"],
        "entry": t["entry"],
        "exit": exit_price,
        "pnl": net_pnl,
        "fee": t.get("est_fee", 0.0),
        "reason": reason,
        "setup": t.get("reason", ""),
    })
    save_state()
    log(f"CLOSE [{bot_mode}] {t['side']} {sym} @ ${exit_price} | {reason} | Net PnL: {pnl_sign}${abs(net_pnl):.2f} | Equity: ${equity:.2f}")
    send_telegram(
        f"🔔 <b>TRADE CLOSED ({reason})</b>\n"
        f"Pair: <b>{sym}</b> ({t['side']})\n"
        f"Exit: <b>${exit_price}</b>\n"
        f"Net PnL: <b>{pnl_sign}${abs(net_pnl):.2f}</b>\n"
        f"Balance: <b>${equity:.2f}</b>"
    )


def manage_open_trade(sym, info):
    t = open_trades[sym]
    price = info["price"]
    entry = t["entry"]
    side = t["side"]
    margin = t.get("margin", 100.0)
    lev = t.get("leverage", LEVERAGE)
    est_fee = t.get("est_fee", 0.0)
    t["live_price"] = price

    move_pct = (price - entry) / entry if side == "LONG" else (entry - price) / entry
    gross_pnl = margin * lev * move_pct
    t["live_pnl"] = round(gross_pnl - est_fee, 2)

    total_tp_dist = abs(t["tp"] - entry)
    if total_tp_dist > 0:
        if not t.get("breakeven_done"):
            if (side == "LONG" and price >= entry + total_tp_dist * 0.5) or (side == "SHORT" and price <= entry - total_tp_dist * 0.5):
                t["sl"] = entry
                t["breakeven_done"] = True
                log(f"TRAIL BE: {sym} SL moved to Entry ${entry}")
                save_state()

        if not t.get("trail_done"):
            if (side == "LONG" and price >= entry + total_tp_dist * 0.75) or (side == "SHORT" and price <= entry - total_tp_dist * 0.75):
                new_sl = fmt_price(entry + total_tp_dist * 0.5 if side == "LONG" else entry - total_tp_dist * 0.5)
                t["sl"] = new_sl
                t["trail_done"] = True
                log(f"TRAIL LOCK +50%: {sym} SL moved to ${new_sl}")
                save_state()

    if side == "LONG":
        if price >= t["tp"]:
            close_trade(sym, price, "TP HIT")
        elif price <= t["sl"]:
            close_trade(sym, price, "TRAIL SL" if t.get("trail_done") else "SL HIT")
    else:
        if price <= t["tp"]:
            close_trade(sym, price, "TP HIT")
        elif price >= t["sl"]:
            close_trade(sym, price, "TRAIL SL" if t.get("trail_done") else "SL HIT")


def run_bot():
    global equity, bot_status, bot_mode, auto_pilot, current_day, daily_start_equity
    global LEVERAGE, MIN_RADAR_ENTRY, consecutive_losses, pause_until_ts
    global wins_count, losses_count, gross_profit_sum, gross_loss_sum, peak_equity, max_drawdown_pct

    load_state()
    log("RBXAI v6.3 PRO (Parallel + Persistence + 1H Filter + Risk Mgmt) Started...")
    send_telegram(
        "🚀 <b>RBXAI v6.3 PRO Started!</b>\n"
        "Upgrades: <b>Parallel Scanning, Firebase Persistence, 1H Trend Filter, 1.5% Risk Sizing, Consecutive Loss Pause</b>"
    )

    all_targets = [(s, False) for s in CRYPTO_SYMBOLS] + [(s, True) for s in COMMODITY_SYMBOLS.keys()]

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
                    try:
                        LEVERAGE = int(settings.get("leverage"))
                    except Exception:
                        pass
                if settings.get("min_radar"):
                    try:
                        MIN_RADAR_ENTRY = int(settings.get("min_radar"))
                    except Exception:
                        pass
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
                    log("🔄 Account Reloaded to $1000.00 Fresh!")

            btc_bias = get_btc_guard_bias()
            in_kz = is_kill_zone()

            manual = firebase_get("rbxai_bot/manual_order")
            if isinstance(manual, dict) and manual.get("status") == "PENDING":
                msym = manual.get("symbol", "BTCUSDT")
                mside = manual.get("side", "LONG")
                if msym not in open_trades and len(open_trades) < MAX_OPEN_TRADES:
                    is_comm = msym in COMMODITY_SYMBOLS
                    minfo = analyze_smc_pro(msym, btc_bias, in_kz, is_commodity=is_comm)
                    if minfo:
                        msl = minfo["sl_long"] if mside == "LONG" else minfo["sl_short"]
                        open_trade(msym, mside, minfo["price"], msl, "Manual Quick Order")
                firebase_patch("rbxai_bot/manual_order", {"status": "DONE"})

            paused_daily = (daily_start_equity - equity) / max(daily_start_equity, 1.0) >= DAILY_MAX_LOSS_PCT
            paused_consec = time.time() < pause_until_ts
            radar_dict = {}
            top_coin, top_pct = "BTC", 0

            # Parallel Scanning of all 13 assets
            results = []
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
                futures = [
                    executor.submit(scan_single_asset, sym, is_comm, btc_bias, in_kz)
                    for sym, is_comm in all_targets
                ]
                for fut in as_completed(futures):
                    res = fut.result()
                    if res:
                        results.append(res)

            for sym, is_comm, info, news, chg in results:
                news_blocked = (
                    (info["action"] == "LONG" and news["bias"] == "BEARISH") or
                    (info["action"] == "SHORT" and news["bias"] == "BULLISH")
                )
                status_text = f"NEWS BLOCK | {info['status']}" if news_blocked else info["status"]

                radar_dict[sym] = {
                    "pct": info["radar_pct"],
                    "status": status_text,
                    "price": info["price"],
                    "dir": info["direction"],
                    "type": "COMMODITY" if is_comm else "CRYPTO",
                    "change_pct": chg,
                    "news": news["bias"],
                    "headline": news["headline"],
                }
                if info["radar_pct"] > top_pct:
                    top_pct = info["radar_pct"]
                    top_coin = sym.replace("USDT", "")

                if sym in open_trades:
                    manage_open_trade(sym, info)
                elif (
                    not paused_daily
                    and not paused_consec
                    and bot_status == "ACTIVE"
                    and auto_pilot
                    and len(open_trades) < MAX_OPEN_TRADES
                    and time.time() >= cooldown_until.get(sym, 0)
                ):
                    if info["action"] in ("LONG", "SHORT") and not news_blocked:
                        sl = info["sl_long"] if info["action"] == "LONG" else info["sl_short"]
                        open_trade(
                            sym,
                            info["action"],
                            info["price"],
                            sl,
                            f"{info['status']} ({info['radar_pct']}%) | News:{news['bias']}",
                        )

            open_pnl = sum(t["live_pnl"] for t in open_trades.values())
            live_equity = round(equity + open_pnl, 2)
            total_pnl = round(live_equity - START_EQUITY, 2)
            pnl_str = f"-${abs(total_pnl):.2f}" if total_pnl < 0 else f"+${total_pnl:.2f}"

            total_trades = wins_count + losses_count
            win_rate = round((wins_count / total_trades) * 100, 1) if total_trades > 0 else 0.0
            profit_factor = round(gross_profit_sum / gross_loss_sum, 2) if gross_loss_sum > 0 else (round(gross_profit_sum, 2) if gross_profit_sum > 0 else 0.0)

            if open_trades:
                active_text = f"{len(open_trades)} / 2 ACTIVE"
            elif paused_daily:
                active_text = "DAILY LOSS PAUSE"
            elif paused_consec:
                active_text = "CONSEC LOSS REST"
            else:
                active_text = "SCANNING v6.3 PRO..."

            scan_time = round(time.time() - loop_start, 2)

            firebase_patch("rbxai_bot/stats", {
                "balance": f"${live_equity:.2f}",
                "pnl": pnl_str,
                "active_trade": active_text,
                "active_trades": list(open_trades.values()),
                "radar": radar_dict,
                "win_rate": f"{win_rate}%",
                "profit_factor": profit_factor,
                "max_drawdown": f"{round(max_drawdown_pct, 2)}%",
                "wins": wins_count,
                "losses": losses_count,
                "scan_time_sec": scan_time,
                "last_log": f"[{bot_mode}] v6.3 PRO | {scan_time}s | Lev:{LEVERAGE}x | Min:{MIN_RADAR_ENTRY}% | BTC:{btc_bias} | Top:{top_coin} {top_pct}%",
            })

            log(f"[{bot_mode}] v6.3 PRO ({scan_time}s) Lev:{LEVERAGE}x Min:{MIN_RADAR_ENTRY}% | BTC:{btc_bias} | Top:{top_coin} {top_pct}% | Open:{len(open_trades)}/2 | Bal:${live_equity:.2f} | WR:{win_rate}%")
        except Exception as e:
            log(f"Loop error recovered: {e}")

        time.sleep(CHECK_INTERVAL_SEC)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RBXAI v6.3 PRO Running!")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_bot()

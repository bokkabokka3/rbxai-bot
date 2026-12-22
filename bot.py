import os
import time
import threading
import requests
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# ==========================================
#   RBXAI v4.0 — HYBRID AI TRADING ENGINE
# ==========================================
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
START_EQUITY = 1000.0
MIN_CONFLUENCE_SCORE = 7     # 10 కి కనీసం 7 పాయింట్లు వస్తేనే ఎంట్రీ
DAILY_MAX_LOSS_PCT = 0.03    # రోజుకు 3% లాస్ వస్తే ఆటో-పాజ్
COOLDOWN_SECONDS = 1800      # SL హిట్ అయితే 30 నిమిషాలు వెయిట్
MAX_OPEN_TRADES = 2          # ఒకేసారి గరిష్టంగా 2 ట్రేడ్స్ మాత్రమే
ROUND_TRIP_FEE = 0.0004      # Maker fee 0.04% అంచనా
CHECK_INTERVAL_SEC = 60      # ప్రతి 1 నిమిషానికి స్కాన్ చేస్తుంది

FIREBASE_URL = "https://rajcryptoaialgo-default-rtdb.firebaseio.com"

BULLISH_WORDS = ["etf", "inflow", "rally", "surge", "bullish", "approved", "adoption", "buy", "upgrade", "rate cut", "record high"]
BEARISH_WORDS = ["hack", "crash", "lawsuit", "sec", "ban", "outflow", "dump", "bearish", "liquidat", "exploit", "fear", "war", "tariff"]

equity = START_EQUITY
daily_start_equity = START_EQUITY
current_day = datetime.now(timezone.utc).date()
open_trades = {}
cooldown_until = {}
sentiment_cache = {"time": 0, "fg": 50, "fg_label": "Neutral", "news_net": 0}


def log(msg):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


def push_to_firebase(path, data):
    try:
        if FIREBASE_URL:
            requests.patch(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
    except Exception:
        pass


def get_klines(symbol, interval="5m", limit=250):
    url = f"https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    try:
        res = requests.get(url, timeout=10)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        log(f"Kline error ({symbol} {interval}): {e}")
    return []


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
        return [50.0] * len(closes)
    gains = [max(closes[i] - closes[i - 1], 0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0) for i in range(1, len(closes))]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    rsis = [50.0] * (period + 1)
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        rsis.append(100.0 if avg_loss == 0 else 100 - (100 / (1 + avg_gain / avg_loss)))
    return rsis


def update_sentiment():
    now = time.time()
    if now - sentiment_cache["time"] < 900:
        return sentiment_cache
    fg_val, fg_label, news_net = 50, "Neutral", 0
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=1", timeout=8)
        if r.status_code == 200:
            d = r.json()["data"][0]
            fg_val, fg_label = int(d["value"]), d["value_classification"]
    except Exception:
        pass
    try:
        r = requests.get("https://min-api.cryptocompare.com/data/v2/news/?lang=EN", timeout=10)
        if r.status_code == 200:
            bull = bear = 0
            for a in r.json().get("Data", [])[:15]:
                t = a.get("title", "").lower()
                bull += sum(1 for w in BULLISH_WORDS if w in t)
                bear += sum(1 for w in BEARISH_WORDS if w in t)
            news_net = bull - bear
    except Exception:
        pass
    sentiment_cache.update({"time": now, "fg": fg_val, "fg_label": fg_label, "news_net": news_net})
    log(f"Sentiment -> F&G: {fg_val} ({fg_label}) | News Net: {news_net:+d}")
    return sentiment_cache


def analyze_symbol(symbol):
    k15 = get_klines(symbol, "15m", 250)
    k5 = get_klines(symbol, "5m", 250)
    if len(k15) < 210 or len(k5) < 210:
        return None

    c15 = [float(x[4]) for x in k15]
    ema200_15 = calc_ema(c15, 200)
    ema9_15 = calc_ema(c15, 9)
    ema21_15 = calc_ema(c15, 21)

    o5 = [float(x[1]) for x in k5]
    h5 = [float(x[2]) for x in k5]
    l5 = [float(x[3]) for x in k5]
    c5 = [float(x[4]) for x in k5]
    v5 = [float(x[5]) for x in k5]

    ema200_5 = calc_ema(c5, 200)
    ema9_5 = calc_ema(c5, 9)
    ema21_5 = calc_ema(c5, 21)
    rsi5 = calc_rsi(c5, 14)

    i, prev = len(c5) - 2, len(c5) - 3
    if abs(ema9_15[-2] - ema21_15[-2]) / c15[-2] < 0.0012:
        return {"action": "HOLD", "price": c5[i], "rsi": round(rsi5[i], 1), "ema9": ema9_5[i], "ema21": ema21_5[i], "prev_ema9": ema9_5[prev], "prev_ema21": ema21_5[prev]}

    sent = update_sentiment()
    vol_spike = v5[i] >= (sum(v5[i - 20 : i]) / 20.0) * 1.2

    # LONG
    if c15[-2] > ema200_15[-2] and ema9_15[-2] > ema21_15[-2] and c5[i] > ema200_5[i] and ema9_5[i] > ema21_5[i]:
        s = 0
        if (l5[prev] <= ema9_5[prev] * 1.001 and c5[prev] > ema9_5[prev]) and (l5[prev] > ema21_5[prev]) and (c5[i] > h5[prev] and c5[i] > o5[i]):
            s += 3
        if c5[i] > max(h5[i - 25 : i - 3]) * 0.998:
            s += 2
        if l5[prev] <= min(l5[i - 20 : prev]) * 1.001 or vol_spike:
            s += 2
        if 40 <= rsi5[i] <= 66 and rsi5[i] > rsi5[prev]:
            s += 2
        if sent["fg"] < 78 and sent["news_net"] >= -2:
            s += 1
        if s >= MIN_CONFLUENCE_SCORE:
            return {"action": "BUY", "price": c5[i], "sl": min(l5[prev], min(l5[i - 5 : i])), "score": s, "rsi": round(rsi5[i], 1), "ema9": ema9_5[i], "ema21": ema21_5[i]}

    # SHORT
    if c15[-2] < ema200_15[-2] and ema9_15[-2] < ema21_15[-2] and c5[i] < ema200_5[i] and ema9_5[i] < ema21_5[i]:
        s = 0
        if (h5[prev] >= ema9_5[prev] * 0.999 and c5[prev] < ema9_5[prev]) and (h5[prev] < ema21_5[prev]) and (c5[i] < l5[prev] and c5[i] < o5[i]):
            s += 3
        if c5[i] < min(l5[i - 25 : i - 3]) * 1.002:
            s += 2
        if h5[prev] >= max(h5[i - 20 : prev]) * 0.999 or vol_spike:
            s += 2
        if 34 <= rsi5[i] <= 60 and rsi5[i] < rsi5[prev]:
            s += 2
        if sent["fg"] > 22 and sent["news_net"] <= 2:
            s += 1
        if s >= MIN_CONFLUENCE_SCORE:
            return {"action": "SELL", "price": c5[i], "sl": max(h5[prev], max(h5[i - 5 : i])), "score": s, "rsi": round(rsi5[i], 1), "ema9": ema9_5[i], "ema21": ema21_5[i]}

    return {"action": "HOLD", "price": c5[i], "rsi": round(rsi5[i], 1), "ema9": ema9_5[i], "ema21": ema21_5[i], "prev_ema9": ema9_5[prev], "prev_ema21": ema21_5[prev]}


def manage_open_trade(symbol, info):
    global equity
    trade = open_trades[symbol]
    price, side, entry, sl, rsi = info["price"], trade["side"], trade["entry"], trade["sl"], info.get("rsi", 50)
    exit_reason = None

    if side == "BUY":
        if price <= sl:
            exit_reason = "SL HIT"
        elif info["ema9"] < info["ema21"] and info.get("prev_ema9", info["ema9"]) >= info.get("prev_ema21", info["ema21"]):
            exit_reason = "9/21 EMA CROSS EXIT"
        elif price > entry and rsi >= 78:
            exit_reason = "RSI OVERBOUGHT PROFIT BOOK"
        pnl_pct = (price - entry) / entry
    else:
        if price >= sl:
            exit_reason = "SL HIT"
        elif info["ema9"] > info["ema21"] and info.get("prev_ema9", info["ema9"]) <= info.get("prev_ema21", info["ema21"]):
            exit_reason = "9/21 EMA CROSS EXIT"
        elif price < entry and rsi <= 22:
            exit_reason = "RSI OVERSOLD PROFIT BOOK"
        pnl_pct = (entry - price) / entry

    if exit_reason:
        net_pct = pnl_pct - ROUND_TRIP_FEE
        equity *= (1 + net_pct)
        log(f"EXIT {side} {symbol} @ {price:.4f} | {exit_reason} | Net: {net_pct*100:+.2f}% | Equity: ${equity:.2f}")
        if exit_reason == "SL HIT":
            cooldown_until[symbol] = time.time() + COOLDOWN_SECONDS
        del open_trades[symbol]
        push_to_firebase("bot_stats", {"equity": round(equity, 2), "last_event": f"EXIT {symbol} {exit_reason}"})


def run_bot():
    global current_day, daily_start_equity
    log("RBXAI v4.0 Hybrid AI Engine Started...")
    while True:
        today = datetime.now(timezone.utc).date()
        if today != current_day:
            current_day = today
            daily_start_equity = equity
            log(f"New Day Reset | Starting Equity: ${daily_start_equity:.2f}")

        if (daily_start_equity - equity) / daily_start_equity >= DAILY_MAX_LOSS_PCT:
            log("DAILY MAX LOSS HIT (3%). Bot paused today.")
            time.sleep(300)
            continue

        for sym in SYMBOLS:
            info = analyze_symbol(sym)
            if not info:
                continue
            if sym in open_trades:
                manage_open_trade(sym, info)
                continue
            if len(open_trades) >= MAX_OPEN_TRADES or time.time() < cooldown_until.get(sym, 0):
                continue
            if info["action"] in ("BUY", "SELL"):
                open_trades[sym] = {"side": info["action"], "entry": info["price"], "sl": info["sl"], "score": info["score"]}
                log(f"ENTRY {info['action']} {sym} @ {info['price']:.4f} | SL: {info['sl']:.4f} | Score: {info['score']}/10")
                push_to_firebase("signals", {"symbol": sym, "side": info["action"], "entry": info["price"], "sl": info["sl"], "score": info["score"]})

        time.sleep(CHECK_INTERVAL_SEC)


# ==========================================
#   RENDER PORT BINDING (No Timeout Fix)
# ==========================================
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RBXAI v4.0 is running!")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_bot()

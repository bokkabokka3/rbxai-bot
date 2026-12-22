import os
import time
import threading
import requests
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# ==========================================
#   RBXAI v4.0 — FULL RADAR + POSITION ENGINE
# ==========================================
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "SUIUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT", "AVAXUSDT"]
START_EQUITY = 1000.0
MIN_RADAR_ENTRY = 75         # 75% పైన ఉంటేనే ఎంట్రీ
DAILY_MAX_LOSS_PCT = 0.03    # రోజుకు 3% లాస్ వస్తే ఆటో-పాజ్
COOLDOWN_SECONDS = 1800      # SL హిట్ అయితే 30 నిమిషాలు వెయిట్
MAX_OPEN_TRADES = 2
ROUND_TRIP_FEE = 0.0004
CHECK_INTERVAL_SEC = 30      # ప్రతి 30 సెకన్లకు రాడార్ + పొజిషన్స్ అప్‌డేట్

# ఇదే నీ అసలు Firebase URL
FIREBASE_URL = "https://rbxai-crypto-default-rtdb.firebaseio.com"

equity = START_EQUITY
daily_start_equity = START_EQUITY
current_day = datetime.now(timezone.utc).date()
open_trades = {}
cooldown_until = {}
bot_mode = "PAPER"


def log(msg):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{now}] {msg}", flush=True)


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


def get_klines(symbol, interval="5m", limit=220):
    url = f"https://data-api.binance.vision/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    try:
        res = requests.get(url, timeout=8)
        if res.status_code == 200:
            return res.json()
    except Exception:
        pass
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


def analyze_symbol(symbol):
    k15 = get_klines(symbol, "15m", 220)
    k5 = get_klines(symbol, "5m", 220)
    if len(k15) < 205 or len(k5) < 205:
        return None

    c15 = [float(x[4]) for x in k15]
    ema200_15 = calc_ema(c15, 200)
    ema9_15 = calc_ema(c15, 9)
    ema21_15 = calc_ema(c15, 21)

    h5 = [float(x[2]) for x in k5]
    l5 = [float(x[3]) for x in k5]
    c5 = [float(x[4]) for x in k5]
    v5 = [float(x[5]) for x in k5]

    ema9_5 = calc_ema(c5, 9)
    ema21_5 = calc_ema(c5, 21)
    rsi5 = calc_rsi(c5, 14)

    i, prev = len(c5) - 1, len(c5) - 2
    price = c5[i]
    rsi = rsi5[i]

    trend_up = c15[-1] > ema200_15[-1] and ema9_15[-1] > ema21_15[-1]
    trend_down = c15[-1] < ema200_15[-1] and ema9_15[-1] < ema21_15[-1]
    ema_gap = abs(ema9_5[i] - ema21_5[i]) / price

    radar_pct = 15
    status = "Scanning..."
    direction = "WAIT"

    if trend_up:
        direction = "BUY"
        radar_pct += 25
        status = "15m Trend UP"
        if ema9_5[i] > ema21_5[i]:
            radar_pct += 15
        if 42 <= rsi <= 68:
            radar_pct += 20
            status = "Trend + RSI OK"
        if abs(price - ema9_5[i]) / price < 0.004:
            radar_pct += 15
            status = "Near 9 EMA Entry"
        if v5[i] > (sum(v5[i-15:i]) / 15.0):
            radar_pct += 9
    elif trend_down:
        direction = "SELL"
        radar_pct += 25
        status = "15m Trend DOWN"
        if ema9_5[i] < ema21_5[i]:
            radar_pct += 15
        if 32 <= rsi <= 58:
            radar_pct += 20
            status = "Trend + RSI OK"
        if abs(price - ema9_5[i]) / price < 0.004:
            radar_pct += 15
            status = "Near 9 EMA Entry"
        if v5[i] > (sum(v5[i-15:i]) / 15.0):
            radar_pct += 9
    else:
        radar_pct += min(int(ema_gap * 5000), 25)
        if 45 <= rsi <= 55:
            radar_pct += 5

    radar_pct = max(10, min(99, radar_pct))
    action = direction if (radar_pct >= MIN_RADAR_ENTRY and direction in ("BUY", "SELL")) else "HOLD"

    return {
        "symbol": symbol.replace("USDT", ""),
        "full_symbol": symbol,
        "action": action,
        "direction": direction,
        "price": round(price, 4),
        "rsi": round(rsi, 1),
        "radar_pct": radar_pct,
        "status": status,
        "ema9": ema9_5[i],
        "ema21": ema21_5[i],
        "prev_ema9": ema9_5[prev],
        "prev_ema21": ema21_5[prev],
        "sl": round(min(l5[i-5:i]) if direction == "BUY" else max(h5[i-5:i]), 4)
    }


def manage_open_trade(sym, info):
    global equity
    trade = open_trades[sym]
    price, side, entry, sl, rsi = info["price"], trade["side"], trade["entry"], trade["sl"], info["rsi"]
    exit_reason = None

    if side == "BUY":
        if price <= sl:
            exit_reason = "SL HIT"
        elif info["ema9"] < info["ema21"] and info["prev_ema9"] >= info["prev_ema21"]:
            exit_reason = "9/21 EMA CROSS EXIT"
        elif price > entry and rsi >= 78:
            exit_reason = "RSI OVERBOUGHT EXIT"
        pnl_pct = (price - entry) / entry
    else:
        if price >= sl:
            exit_reason = "SL HIT"
        elif info["ema9"] > info["ema21"] and info["prev_ema9"] <= info["prev_ema21"]:
            exit_reason = "9/21 EMA CROSS EXIT"
        elif price < entry and rsi <= 22:
            exit_reason = "RSI OVERSOLD EXIT"
        pnl_pct = (entry - price) / entry

    trade["current_price"] = price
    trade["pnl_pct"] = round(pnl_pct * 100, 2)

    if exit_reason:
        net_pct = pnl_pct - ROUND_TRIP_FEE
        equity *= (1 + net_pct)
        log(f"EXIT {side} {sym} @ {price} | {exit_reason} | Net: {net_pct*100:+.2f}% | Equity: ${equity:.2f}")
        if exit_reason == "SL HIT":
            cooldown_until[sym] = time.time() + COOLDOWN_SECONDS
        del open_trades[sym]
        firebase_patch("rbxai_bot/last_exit", {
            "symbol": sym,
            "reason": exit_reason,
            "net_pct": round(net_pct * 100, 2),
            "time": datetime.now(timezone.utc).strftime("%H:%M:%S")
        })


def run_bot():
    global bot_mode, current_day, daily_start_equity
    log("RBXAI v4.0 Synced to rbxai-crypto Firebase...")
    while True:
        today = datetime.now(timezone.utc).date()
        if today != current_day:
            current_day = today
            daily_start_equity = equity

        ctrl = firebase_get("bot_control")
        if isinstance(ctrl, dict):
            bot_mode = ctrl.get("mode", bot_mode)

        paused = (daily_start_equity - equity) / daily_start_equity >= DAILY_MAX_LOSS_PCT
        radar_list = []

        for sym in SYMBOLS:
            info = analyze_symbol(sym)
            if not info:
                continue

            radar_list.append({
                "coin": info["symbol"],
                "pct": info["radar_pct"],
                "status": info["status"],
                "price": info["price"],
                "rsi": info["rsi"],
                "dir": info["direction"]
            })

            if sym in open_trades:
                manage_open_trade(sym, info)
            elif not paused and len(open_trades) < MAX_OPEN_TRADES and time.time() >= cooldown_until.get(sym, 0):
                if info["action"] in ("BUY", "SELL"):
                    open_trades[sym] = {
                        "symbol": info["symbol"],
                        "side": info["action"],
                        "entry": info["price"],
                        "current_price": info["price"],
                        "sl": info["sl"],
                        "pnl_pct": 0.0
                    }
                    log(f"ENTRY {info['action']} {sym} @ {info['price']} | SL: {info['sl']} | Radar: {info['radar_pct']}%")
                    firebase_patch("rbxai_bot/signals", {
                        "symbol": info["symbol"],
                        "side": info["action"],
                        "entry": info["price"],
                        "sl": info["sl"],
                        "score": info["radar_pct"]
                    })

        if radar_list:
            radar_list.sort(key=lambda x: x["pct"], reverse=True)
            firebase_patch("rbxai_bot", {
                "mode": bot_mode,
                "equity": round(equity, 2),
                "version": "v4.0",
                "paused": paused,
                "updated_at": datetime.now(timezone.utc).strftime("%H:%M:%S"),
                "radar": radar_list,
                "open_trades": list(open_trades.values())
            })
            log(f"[{bot_mode}] Top: {radar_list[0]['coin']} {radar_list[0]['pct']}% | Open: {len(open_trades)} | Equity: ${equity:.2f}")

        time.sleep(CHECK_INTERVAL_SEC)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RBXAI v4.0 Running!")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_bot()

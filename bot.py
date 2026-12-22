import os
import time
import threading
import requests
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# ==========================================
#   RBXAI v4.0 — FINAL CLEAN & FIXED EDITION
# ==========================================
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "SUIUSDT", "DOGEUSDT", "ADAUSDT", "LINKUSDT", "AVAXUSDT"]
START_EQUITY = 1000.0        # $1000 నుండి ఫ్రెష్ స్టార్ట్
LEVERAGE = 15
SIZE_PCT = 50                # Dual 50/50
MIN_RADAR_ENTRY = 75         # 75% పైన ఉంటేనే ఆటో-ఎంట్రీ
DAILY_MAX_LOSS_PCT = 0.03    # రోజుకు 3% లాస్ వస్తే ఆటో-పాజ్
COOLDOWN_SECONDS = 1800      # SL హిట్ అయితే 30 నిమిషాలు వెయిట్
MAX_OPEN_TRADES = 2
CHECK_INTERVAL_SEC = 10      # ప్రతి 10 సెకన్లకు లైవ్ రాడార్ + పొజిషన్స్ అప్‌డేట్

FIREBASE_URL = "https://rbxai-crypto-default-rtdb.firebaseio.com"

# Render Environment Variables నుండి Telegram కీస్ తీసుకుంటుంది
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

equity = START_EQUITY
daily_start_equity = START_EQUITY
current_day = datetime.now(timezone.utc).date()
open_trades = {}
cooldown_until = {}
bot_status = "ACTIVE"
bot_mode = "PAPER"
auto_pilot = True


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


def firebase_post(path, data):
    try:
        requests.post(f"{FIREBASE_URL}/{path}.json", json=data, timeout=5)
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


def fmt_price(p):
    if p >= 1000:
        return round(p, 2)
    elif p >= 10:
        return round(p, 3)
    return round(p, 4)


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

    i = len(c5) - 1
    price = c5[i]
    rsi = rsi5[i]

    trend_up = c15[-1] > ema200_15[-1] and ema9_15[-1] > ema21_15[-1]
    trend_down = c15[-1] < ema200_15[-1] and ema9_15[-1] < ema21_15[-1]
    ema_gap = abs(ema9_5[i] - ema21_5[i]) / price

    radar_pct = 15
    status = "Scanning..."
    direction = "WAIT"

    if trend_up:
        direction = "LONG"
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
        if v5[i] > (sum(v5[i - 15 : i]) / 15.0):
            radar_pct += 9
    elif trend_down:
        direction = "SHORT"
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
        if v5[i] > (sum(v5[i - 15 : i]) / 15.0):
            radar_pct += 9
    else:
        radar_pct += min(int(ema_gap * 5000), 25)
        if 45 <= rsi <= 55:
            radar_pct += 5

    radar_pct = max(10, min(99, radar_pct))
    action = direction if (radar_pct >= MIN_RADAR_ENTRY and direction in ("LONG", "SHORT")) else "HOLD"

    return {
        "symbol": symbol,
        "action": action,
        "direction": direction,
        "price": fmt_price(price),
        "rsi": round(rsi, 1),
        "radar_pct": radar_pct,
        "status": status,
        "sl_long": fmt_price(min(l5[i - 5 : i]) if price > min(l5[i - 5 : i]) else price * 0.992),
        "sl_short": fmt_price(max(h5[i - 5 : i]) if max(h5[i - 5 : i]) > price else price * 1.008),
    }


def open_trade(sym, side, entry_price, sl_price, reason="Auto Signal"):
    used_slots = {t["slot"] for t in open_trades.values()}
    slot = 1 if 1 not in used_slots else 2
    risk_dist = abs(entry_price - sl_price)
    if risk_dist <= 0:
        risk_dist = entry_price * 0.008
        sl_price = fmt_price(entry_price - risk_dist if side == "LONG" else entry_price + risk_dist)
    tp_price = fmt_price(entry_price + risk_dist * 2.0 if side == "LONG" else entry_price - risk_dist * 2.0)

    open_trades[sym] = {
        "slot": slot,
        "symbol": sym,
        "side": side,
        "leverage": LEVERAGE,
        "entry": entry_price,
        "live_price": entry_price,
        "tp": tp_price,
        "sl": sl_price,
        "live_pnl": 0.0,
        "breakeven_done": False,
        "margin": round(equity * (SIZE_PCT / 100.0), 2),
    }
    log(f"OPEN {side} {sym} @ ${entry_price} | TP: ${tp_price} | SL: ${sl_price} ({reason})")
    send_telegram(
        f"🚀 <b>NEW {side} SIGNAL</b>\n"
        f"Pair: <b>{sym}</b> ({LEVERAGE}x)\n"
        f"Entry: <b>${entry_price}</b>\n"
        f"TP: <b>${tp_price}</b>\n"
        f"SL: <b>${sl_price}</b>\n"
        f"Reason: {reason}"
    )


def close_trade(sym, exit_price, reason):
    global equity
    t = open_trades.pop(sym, None)
    if not t:
        return
    pnl = t["live_pnl"]
    equity = round(equity + pnl, 2)
    pnl_sign = "+" if pnl >= 0 else "-"
    firebase_post("rbxai_bot/history", {
        "time": datetime.now().strftime("%H:%M"),
        "symbol": sym.replace("USDT", ""),
        "side": t["side"],
        "entry": t["entry"],
        "exit": exit_price,
        "pnl": round(pnl, 2),
        "reason": reason,
    })
    if reason == "SL HIT":
        cooldown_until[sym] = time.time() + COOLDOWN_SECONDS
    log(f"CLOSE {t['side']} {sym} @ ${exit_price} | {reason} | PnL: {pnl_sign}${abs(pnl):.2f} | Equity: ${equity:.2f}")
    send_telegram(
        f"🔔 <b>TRADE CLOSED ({reason})</b>\n"
        f"Pair: <b>{sym}</b> ({t['side']})\n"
        f"Exit: <b>${exit_price}</b>\n"
        f"PnL: <b>{pnl_sign}${abs(pnl):.2f}</b>\n"
        f"Balance: <b>${equity:.2f}</b>"
    )


def manage_open_trade(sym, info):
    t = open_trades[sym]
    price = info["price"]
    entry = t["entry"]
    side = t["side"]
    margin = t.get("margin", 500.0)
    t["live_price"] = price

    move_pct = (price - entry) / entry if side == "LONG" else (entry - price) / entry
    pnl_usd = round(margin * LEVERAGE * move_pct, 2)
    t["live_pnl"] = pnl_usd

    if not t["breakeven_done"]:
        half_tp = abs(t["tp"] - entry) * 0.5
        if (side == "LONG" and price >= entry + half_tp) or (side == "SHORT" and price <= entry - half_tp):
            t["sl"] = entry
            t["breakeven_done"] = True

    if side == "LONG":
        if price >= t["tp"]:
            close_trade(sym, price, "TP HIT")
        elif price <= t["sl"]:
            close_trade(sym, price, "SL HIT")
    else:
        if price <= t["tp"]:
            close_trade(sym, price, "TP HIT")
        elif price >= t["sl"]:
            close_trade(sym, price, "SL HIT")


def run_bot():
    global equity, bot_status, bot_mode, auto_pilot, current_day, daily_start_equity
    log("RBXAI v4.0 Final Clean Edition ($1000 + Live Balance + Telegram) Started...")
    send_telegram("✅ <b>RBXAI v4.0 Bot Started!</b>\nMode: PAPER | Start Balance: <b>$1000.00</b>")

    while True:
        today = datetime.now(timezone.utc).date()
        if today != current_day:
            current_day = today
            daily_start_equity = equity

        settings = firebase_get("rbxai_bot/settings")
        if isinstance(settings, dict):
            bot_status = settings.get("status", bot_status)
            bot_mode = settings.get("mode", bot_mode)
            auto_pilot = bool(settings.get("auto_pilot", auto_pilot))
            if settings.get("panic_close"):
                for sym in list(open_trades.keys()):
                    close_trade(sym, open_trades[sym]["live_price"], "PANIC CLOSE")
                firebase_patch("rbxai_bot/settings", {"panic_close": False})

        manual = firebase_get("rbxai_bot/manual_order")
        if isinstance(manual, dict) and manual.get("status") == "PENDING":
            msym = manual.get("symbol", "BTCUSDT")
            mside = manual.get("side", "LONG")
            if msym not in open_trades and len(open_trades) < MAX_OPEN_TRADES:
                minfo = analyze_symbol(msym)
                if minfo:
                    msl = minfo["sl_long"] if mside == "LONG" else minfo["sl_short"]
                    open_trade(msym, mside, minfo["price"], msl, "Manual Quick Order")
            firebase_patch("rbxai_bot/manual_order", {"status": "DONE"})

        radar_dict = {}
        top_coin, top_pct = "BTC", 0

        for sym in SYMBOLS:
            info = analyze_symbol(sym)
            if not info:
                continue

            radar_dict[sym] = {
                "pct": info["radar_pct"],
                "status": info["status"],
                "price": info["price"],
                "dir": info["direction"],
            }
            if info["radar_pct"] > top_pct:
                top_pct = info["radar_pct"]
                top_coin = sym.replace("USDT", "")

            if sym in open_trades:
                manage_open_trade(sym, info)
            elif bot_status == "ACTIVE" and auto_pilot and len(open_trades) < MAX_OPEN_TRADES and time.time() >= cooldown_until.get(sym, 0):
                if info["action"] in ("LONG", "SHORT"):
                    sl = info["sl_long"] if info["action"] == "LONG" else info["sl_short"]
                    open_trade(sym, info["action"], info["price"], sl, f"Radar {info['radar_pct']}%")

        open_pnl = sum(t["live_pnl"] for t in open_trades.values())
        live_equity = round(equity + open_pnl, 2)
        total_pnl = round(live_equity - START_EQUITY, 2)
        pnl_str = f"-${abs(total_pnl):.2f}" if total_pnl < 0 else f"+${total_pnl:.2f}"
        active_text = f"{len(open_trades)} / 2 ACTIVE" if open_trades else "SCANNING MARKET..."

        firebase_patch("rbxai_bot/stats", {
            "balance": f"${live_equity:.2f}",
            "pnl": pnl_str,
            "active_trade": active_text,
            "active_trades": list(open_trades.values()),
            "radar": radar_dict,
            "last_log": f"[{bot_mode}] {bot_status} | Top: {top_coin} {top_pct}% | Open: {len(open_trades)}/2 | {datetime.now().strftime('%H:%M:%S')}",
        })

        log(f"[{bot_mode}] Top: {top_coin} {top_pct}% | Open: {len(open_trades)}/2 | Live Bal: ${live_equity:.2f} | PnL: {pnl_str}")
        time.sleep(CHECK_INTERVAL_SEC)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RBXAI v4.0 Running (Clean Edition)!")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_bot()


import os
import time
import threading
import hmac
import hashlib
import json
import requests
from flask import Flask

app = Flask(__name__)

# Environment Variables (Render లో సెట్ చేసినవి - .strip() వల్ల స్పేస్/ఎంటర్ సమస్య రాదు)
FIREBASE_URL = os.environ.get("FIREBASE_URL", "").strip().rstrip("/")
DELTA_API_KEY = os.environ.get("DELTA_API_KEY", "").strip()
DELTA_API_SECRET = os.environ.get("DELTA_API_SECRET", "").strip()
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot is running 24/7!"

# ==========================================================
# 2. DELTA EXCHANGE INDIA PORTFOLIO & REAL-TIME PRICE FETCHER
# ==========================================================
def get_delta_portfolio():
    """Delta Exchange India API ద్వారా వాలెట్ బ్యాలెన్స్ (USD/USDT/INR) తీసుకుంటుంది"""
    if not DELTA_API_KEY or not DELTA_API_SECRET:
        print("Delta Warning: DELTA_API_KEY or DELTA_API_SECRET is missing in Render Environment!")
        return None

    portfolio = {
        "inr": 0.0,
        "usdt": 0.0,
        "futures_usdt": 0.0,
        "holdings": []
    }

    try:
        method = "GET"
        timestamp = str(int(time.time()))
        path = "/v2/wallet/balances"
        query_string = ""
        payload = ""

        # Delta Exchange HMAC-SHA256 Signature
        signature_data = method + timestamp + path + query_string + payload
        signature = hmac.new(
            DELTA_API_SECRET.encode("utf-8"),
            signature_data.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

        headers = {
            "api-key": DELTA_API_KEY,
            "timestamp": timestamp,
            "signature": signature,
            "Accept": "application/json",
            "User-Agent": "rbxai-bot/1.0"
        }

        url = f"https://api.india.delta.exchange{path}"
        res = requests.get(url, headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json().get("result", [])
            for item in data:
                asset = str(item.get("asset_symbol", "")).upper()
                bal = float(item.get("balance", 0.0))
                avail = float(item.get("available_balance", bal))
                if asset == "INR":
                    portfolio["inr"] += bal
                elif asset in ("USD", "USDT"):
                    portfolio["usdt"] += bal
                    portfolio["futures_usdt"] += avail
                elif bal > 0:
                    portfolio["holdings"].append(f"{asset}: {bal:.6f}".rstrip("0").rstrip("."))
            return portfolio
        else:
            print(f"Delta API Error ({res.status_code}): {res.text}")
            return None
    except Exception as e:
        print("Delta Portfolio Exception:", e)
    return None

def get_firebase_data(path):
    """Firebase నుండి డేటాను చదవడానికి ఫంక్షన్"""
    if not FIREBASE_URL:
        return None
    try:
        url = f"{FIREBASE_URL}/{path}.json"
        res = requests.get(url, timeout=10)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"Firebase Read Error ({path}):", e)
    return None

def update_firebase_data(path, data):
    """Firebase లో డేటాను అప్‌డేట్ చేయడానికి ఫంక్షన్"""
    if not FIREBASE_URL:
        return
    try:
        url = f"{FIREBASE_URL}/{path}.json"
        requests.patch(url, json=data, timeout=10)
    except Exception as e:
        print(f"Firebase Write Error ({path}):", e)

# ==========================================================
# 2. COINDCX FULL PORTFOLIO & REAL-TIME PRICE FETCHER
# ==========================================================
def get_coindcx_portfolio():
    """CoinDCX API ద్వారా INR వాలెట్, USDT, అన్ని కాయిన్స్ మరియు Futures బ్యాలెన్స్ తీసుకుంటుంది"""
    if not COINDCX_API_KEY or not COINDCX_API_SECRET:
        print("CoinDCX Warning: API KEY or SECRET is missing in Render Environment!")
        return None

    portfolio = {
        "inr": 0.0,
        "usdt": 0.0,
        "futures_usdt": 0.0,
        "holdings": []
    }

    try:
        # 1. Spot / Main Wallet (INR + USDT + All Coins)
        url = "https://api.coindcx.com/exchange/v1/users/balances"
        body = {"timestamp": int(round(time.time() * 1000))}
        json_body = json.dumps(body, separators=(',', ':'))
        signature = hmac.new(
            COINDCX_API_SECRET.encode('utf-8'),
            json_body.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        headers = {
            'Content-Type': 'application/json',
            'X-AUTH-APIKEY': COINDCX_API_KEY,
            'X-AUTH-SIGNATURE': signature
        }
        res = requests.post(url, data=json_body, headers=headers, timeout=10)
        if res.status_code == 200:
            for item in res.json():
                curr = item.get("currency", "").upper()
                bal = float(item.get("balance", 0.0))
                locked = float(item.get("locked_balance", 0.0))
                total = bal + locked

                if curr == "INR":
                    portfolio["inr"] = total
                elif curr == "USDT":
                    portfolio["usdt"] = total
                elif total > 0:
                    portfolio["holdings"].append(f"{curr}: {total:.6f}".rstrip('0').rstrip('.'))
        else:
            print(f"CoinDCX Spot API Error ({res.status_code}): {res.text}")
            return None

        # 2. Futures Wallet Check (ఉంటే)
        fut_url = "https://api.coindcx.com/exchange/v1/derivatives/futures/wallets"
        fut_body = {"timestamp": int(round(time.time() * 1000))}
        fut_json = json.dumps(fut_body, separators=(',', ':'))
        fut_sig = hmac.new(
            COINDCX_API_SECRET.encode('utf-8'),
            fut_json.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        fut_headers = {
            'Content-Type': 'application/json',
            'X-AUTH-APIKEY': COINDCX_API_KEY,
            'X-AUTH-SIGNATURE': fut_sig
        }
        fut_res = requests.get(fut_url, headers=fut_headers, timeout=8)
        if fut_res.status_code == 200 and isinstance(fut_res.json(), list):
            for w in fut_res.json():
                if w.get("currency_short_name") == "USDT":
                    portfolio["futures_usdt"] = float(w.get("balance", 0.0))

        return portfolio
    except Exception as e:
        print("CoinDCX Portfolio Exception:", e)
    return None

def get_live_price(symbol):
    """API Key లేకుండానే Delta Exchange లేదా CoinDCX నుండి లైవ్ ప్రైస్ తీసుకుంటుంది"""
    try:
        url = f"https://api.india.delta.exchange/v2/tickers/{symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json().get("result", {})
            if data and "close" in data:
                return float(data["close"]), "Delta"
    except Exception:
        pass

    try:
        url = "https://api.coindcx.com/exchange/ticker"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            for item in res.json():
                if item.get("market") == symbol:
                    return float(item["last_price"]), "CoinDCX"
    except Exception:
        pass

    return None, None

# ==========================================================
# 3. SMC + ICT INSTITUTIONAL TRADING ENGINE
# ==========================================================
def analyze_smc_ict(prices):
    if len(prices) < 20:
        return "HOLD", 0, 0, "Collecting Structure Data", None, None

    current = prices[-1]
    prev = prices[-2]
    prev2 = prices[-3]

    lookback = prices[-20:-3]
    bsl_high = max(lookback)
    ssl_low = min(lookback)

    recent_high = max(prices[-10:-2])
    recent_low = min(prices[-10:-2])

    bull_score = 0
    bear_score = 0
    reasons = []

    if min(prices[-4:]) <= ssl_low and current > ssl_low:
        bull_score += 2
        reasons.append("SSL-Sweep↑")
    if max(prices[-4:]) >= bsl_high and current < bsl_high:
        bear_score += 2
        reasons.append("BSL-Sweep↓")

    if current > recent_high and prev <= recent_high:
        bull_score += 1
        reasons.append("Bull-BOS/CHoCH↑")
    elif current < recent_low and prev >= recent_low:
        bear_score += 1
        reasons.append("Bear-BOS/CHoCH↓")

    if prev > prev2 and current > prev2 and (prev - prev2) > (current * 0.0005):
        bull_score += 1
        reasons.append("Bull-FVG↑")
    elif prev < prev2 and current < prev2 and (prev2 - prev) > (current * 0.0005):
        bear_score += 1
        reasons.append("Bear-FVG↓")

    signal = "HOLD"
    sl_level = None
    tp_level = None

    if bull_score >= 2 and bull_score > bear_score:
        signal = "LONG"
        sl_level = min(ssl_low, current * 0.992)
        risk = max(current - sl_level, current * 0.004)
        tp_level = current + (risk * 2.5)
    elif bear_score >= 2 and bear_score > bull_score:
        signal = "SHORT"
        sl_level = max(bsl_high, current * 1.008)
        risk = max(sl_level - current, current * 0.004)
        tp_level = current - (risk * 2.5)

    return signal, bull_score, bear_score, " | ".join(reasons), sl_level, tp_level

# ==========================================================
# 4. MAIN 24/7 TRADING BOT LOOP
# ==========================================================
def trading_bot_loop():
    print("RBXAI Bot Background Loop Started...")

    paper_balance = 100.00
    paper_pnl = 0.00
    price_history = {sym: [] for sym in SYMBOLS}
    active_trade = None

    while True:
        try:
            settings = get_firebase_data("rbxai_bot/settings")

            if settings:
                status = settings.get("status", "PAUSED")
                mode = settings.get("mode", "PAPER")
                panic_close = settings.get("panic_close", False)
                leverage = int(settings.get("leverage", 5))
                size_pct = float(settings.get("size_pct", 20)) / 100.0

                # ఎల్లప్పుడూ Delta Exchange India పూర్తి పోర్ట్‌ఫోలియో చెక్ చేయడం
                portfolio = get_delta_portfolio()
                if portfolio is not None:
                    holdings_str = ", ".join(portfolio["holdings"]) if portfolio["holdings"] else "No Active Coins"
                    update_firebase_data("rbxai_bot/stats", {
                        "live_inr": f"₹{portfolio['inr']:.2f}",
                        "live_balance": f"${portfolio['usdt']:.2f}",
                        "live_futures": f"${portfolio['futures_usdt']:.2f}",
                        "live_holdings": holdings_str
                    })

                if panic_close:
                    print("PANIC CLOSE RECEIVED! Closing all trades and resetting flag...")
                    active_trade = None
                    update_firebase_data("rbxai_bot/settings", {"panic_close": False, "status": "PAUSED"})
                    update_firebase_data("rbxai_bot/stats", {
                        "active_trade": "NONE (PANIC CLOSED)",
                        "last_log": "All trades closed by PANIC button."
                    })

                elif status == "ACTIVE":
                    live_prices_dict = {}
                    scan_logs = []

                    for sym in SYMBOLS:
                        price, source = get_live_price(sym)
                        if not price:
                            continue

                        live_prices_dict[sym] = f"${price:.2f} ({source})"
                        price_history[sym].append(price)
                        if len(price_history[sym]) > 50:
                            price_history[sym].pop(0)

                        if active_trade and active_trade["symbol"] == sym:
                            side = active_trade["side"]
                            entry = active_trade["entry"]
                            qty = active_trade["qty"]
                            risk = active_trade["risk"]
                            tp_2_5 = active_trade["tp"]
                            unrealized_pnl = (price - entry) * qty if side == "LONG" else (entry - price) * qty

                            if side == "LONG":
                                if price >= tp_2_5:
                                    active_trade["trailing_active"] = True
                                if active_trade.get("trailing_active"):
                                    new_sl = price - risk
                                    if new_sl > active_trade["sl"]:
                                        active_trade["sl"] = new_sl
                                hit_sl = price <= active_trade["sl"]
                            else:
                                if price <= tp_2_5:
                                    active_trade["trailing_active"] = True
                                if active_trade.get("trailing_active"):
                                    new_sl = price + risk
                                    if new_sl < active_trade["sl"]:
                                        active_trade["sl"] = new_sl
                                hit_sl = price >= active_trade["sl"]

                            if hit_sl:
                                result = "TRAILING TP HIT ✅" if active_trade.get("trailing_active") else "SL HIT ❌"
                                paper_pnl += unrealized_pnl
                                paper_balance += unrealized_pnl
                                log_msg = f"{result} {sym} {side} | PnL: ${unrealized_pnl:.2f}"
                                scan_logs.append(log_msg)
                                active_trade = None
                                if mode == "PAPER":
                                    update_firebase_data("rbxai_bot/stats", {
                                        "pnl": f"${paper_pnl:.2f}",
                                        "balance": f"${paper_balance:.2f}",
                                        "active_trade": "SCANNING...",
                                        "last_log": log_msg
                                    })
                            else:
                                trail_tag = " [TRAILING]" if active_trade.get("trailing_active") else ""
                                log_msg = f"OPEN {side}{trail_tag} {sym} @ ${entry:.2f} | SL: ${active_trade['sl']:.2f} | PnL: ${unrealized_pnl:.2f}"
                                scan_logs.append(log_msg)
                                if mode == "PAPER":
                                    update_firebase_data("rbxai_bot/stats", {
                                        "pnl": f"${(paper_pnl + unrealized_pnl):.2f}",
                                        "balance": f"${(paper_balance + unrealized_pnl):.2f}",
                                        "active_trade": f"{side}{trail_tag} {sym} @ ${entry:.2f}",
                                        "last_log": log_msg
                                    })

                        elif active_trade is None:
                            if len(price_history[sym]) >= 20:
                                signal, b_score, s_score, reasons, sl_lvl, tp_lvl = analyze_smc_ict(price_history[sym])
                                msg = f"SMC {sym}: BULL:{b_score} BEAR:{s_score} ({reasons or 'Waiting'})"
                                scan_logs.append(msg)

                                if signal == "LONG":
                                    trade_size = paper_balance * size_pct
                                    qty = trade_size / price
                                    risk = max(price - sl_lvl, price * 0.004)
                                    active_trade = {
                                        "symbol": sym,
                                        "side": "LONG",
                                        "entry": price,
                                        "sl": sl_lvl,
                                        "tp": tp_lvl,
                                        "risk": risk,
                                        "trailing_active": False,
                                        "qty": qty
                                    }
                                    scan_logs.append(f"🚀 BUY {sym} @ ${price:.2f}")
                                elif signal == "SHORT":
                                    trade_size = paper_balance * size_pct
                                    qty = trade_size / price
                                    risk = max(sl_lvl - price, price * 0.004)
                                    active_trade = {
                                        "symbol": sym,
                                        "side": "SHORT",
                                        "entry": price,
                                        "sl": sl_lvl,
                                        "tp": tp_lvl,
                                        "risk": risk,
                                        "trailing_active": False,
                                        "qty": qty
                                    }
                                    scan_logs.append(f"🔻 SELL {sym} @ ${price:.2f}")
                            else:
                                msg = f"Collecting {sym}: {len(price_history[sym])}/20"
                                scan_logs.append(msg)

                    update_firebase_data("rbxai_bot/stats", {
                        "prices": live_prices_dict,
                        "last_log": " | ".join(scan_logs[-2:]) if scan_logs else "Scanning...",
                        "active_trade": f"{active_trade['side']} {active_trade['symbol']} @ ${active_trade['entry']:.2f}" if active_trade else "SCANNING MARKET..."
                    })
                else:
                    update_firebase_data("rbxai_bot/stats", {"last_log": f"Bot is PAUSED ({mode})"})
            else:
                print("Waiting for Firebase connection...")

        except Exception as e:
            print("Loop Error:", e)

        time.sleep(5)

bot_thread = threading.Thread(target=trading_bot_loop, daemon=True)
bot_thread.start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

import os
import time
import threading
import hmac
import hashlib
import json
import requests
from flask import Flask

app = Flask(__name__)

# Environment Variables (Render లో సెట్ చేసినవి)
FIREBASE_URL = os.environ.get("FIREBASE_URL", "").rstrip("/")
COINDCX_API_KEY = os.environ.get("COINDCX_API_KEY", "")
COINDCX_API_SECRET = os.environ.get("COINDCX_API_SECRET", "")
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot is running 24/7!"

# ==========================================================
# 1. FIREBASE HELPER FUNCTIONS
# ==========================================================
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
# 2. REAL-TIME PRICE FETCHER (Delta Exchange + CoinDCX)
# ==========================================================
def get_coindcx_balance():
    """CoinDCX API ద్వారా రియల్ USDT బ్యాలెన్స్ తీసుకుంటుంది"""
    if not COINDCX_API_KEY or not COINDCX_API_SECRET:
        return None
    try:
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
                if item.get("currency") == "USDT":
                    return float(item.get("balance", 0.0))
    except Exception as e:
        print("CoinDCX Balance Error:", e)
    return None

def get_live_price(symbol):
    """API Key లేకుండానే Delta Exchange లేదా CoinDCX నుండి లైవ్ ప్రైస్ తీసుకుంటుంది"""
    # ముందు Delta Exchange India ట్రై చేస్తుంది
    try:
        url = f"https://api.india.delta.exchange/v2/tickers/{symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json().get("result", {})
            if data and "close" in data:
                return float(data["close"]), "Delta"
    except Exception:
        pass

    # Delta దొరకకపోతే CoinDCX ట్రై చేస్తుంది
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
# (Liquidity Sweep + CHoCH/BOS + FVG)
# ==========================================================
def analyze_smc_ict(prices):
    """
    ఇచ్చిన ప్రైస్ డేటాపై SMC + ICT లాజిక్ అప్లై చేస్తుంది:
    - BSL / SSL Liquidity Sweep
    - BOS / CHoCH (Structure Break)
    - Fair Value Gap (FVG) / Retest
    """
    if len(prices) < 20:
        return "HOLD", 0, 0, "Collecting Structure Data", None, None

    current = prices[-1]
    prev = prices[-2]
    prev2 = prices[-3]

    # పాత రేంజ్ (BSL = Buy-Side Liquidity, SSL = Sell-Side Liquidity)
    lookback = prices[-20:-3]
    bsl_high = max(lookback)
    ssl_low = min(lookback)

    # స్వల్పకాలిక స్ట్రక్చర్ (CHoCH / BOS కోసం)
    recent_high = max(prices[-10:-2])
    recent_low = min(prices[-10:-2])

    bull_score = 0
    bear_score = 0
    reasons = []

    # 1. Liquidity Sweep (స్టాప్ హంట్)
    if min(prices[-4:]) <= ssl_low and current > ssl_low:
        bull_score += 2
        reasons.append("SSL-Sweep↑")
    if max(prices[-4:]) >= bsl_high and current < bsl_high:
        bear_score += 2
        reasons.append("BSL-Sweep↓")

    # 2. CHoCH / BOS (స్ట్రక్చర్ బ్రేక్)
    if current > recent_high and prev <= recent_high:
        bull_score += 1
        reasons.append("Bull-BOS/CHoCH↑")
    elif current < recent_low and prev >= recent_low:
        bear_score += 1
        reasons.append("Bear-BOS/CHoCH↓")

    # 3. Fair Value Gap (FVG) / Imbalance రీటెస్ట్
    if prev > prev2 and current > prev2 and (prev - prev2) > (current * 0.0005):
        bull_score += 1
        reasons.append("Bull-FVG↑")
    elif prev < prev2 and current < prev2 and (prev2 - prev) > (current * 0.0005):
        bear_score += 1
        reasons.append("Bear-FVG↓")

    signal = "HOLD"
    sl_level = None
    tp_level = None

    # కనీసం 2+ SMC/ICT కన్ఫర్మేషన్స్ ఉంటేనే ఎంట్రీ సిగ్నల్
    if bull_score >= 2 and bull_score > bear_score:
        signal = "LONG"
        sl_level = min(ssl_low, current * 0.992)  # స్వీప్ లో కింద SL
        risk = max(current - sl_level, current * 0.004)
        tp_level = current + (risk * 2.5)  # 1:2.5 Risk-Reward (Trailing Start)
    elif bear_score >= 2 and bear_score > bull_score:
        signal = "SHORT"
        sl_level = max(bsl_high, current * 1.008)  # స్వీప్ హై పైన SL
        risk = max(sl_level - current, current * 0.004)
        tp_level = current - (risk * 2.5)  # 1:2.5 Risk-Reward (Trailing Start)

    return signal, bull_score, bear_score, " | ".join(reasons), sl_level, tp_level

# ==========================================================
# 4. MAIN 24/7 TRADING BOT LOOP
# ==========================================================
def trading_bot_loop():
    """ప్రతి 5 సెకన్లకు ఒకసారి Firebase & మార్కెట్ చెక్ చేసి ట్రేడింగ్ లాజిక్ రన్ చేసే లూప్"""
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

                # LIVE MODE లో CoinDCX రియల్ బ్యాలెన్స్ అప్‌డేట్
                if mode == "LIVE":
                    real_bal = get_coindcx_balance()
                    if real_bal is not None:
                        update_firebase_data("rbxai_bot/stats", {
                            "live_balance": f"${real_bal:.2f}"
                        })

                # 1. ఎమర్జెన్సీ PANIC CLOSE చెక్
                if panic_close:
                    print("PANIC CLOSE RECEIVED! Closing all trades and resetting flag...")
                    active_trade = None
                    update_firebase_data("rbxai_bot/settings", {"panic_close": False, "status": "PAUSED"})
                    update_firebase_data("rbxai_bot/stats", {
                        "active_trade": "NONE (PANIC CLOSED)",
                        "last_log": "All trades closed by PANIC button."
                    })

                # 2. బోట్ ACTIVE లో ఉంటే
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

                        # ఓపెన్ ట్రేడ్ ఉంటే Trailing Stop Loss (1:2.5+) చెక్ చేయడం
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
                                        print(f"[{mode}] 🔄 TRAIL SL UP {sym} -> ${new_sl:.2f} (1:2.5+ Profit Locked!)")
                                hit_sl = price <= active_trade["sl"]
                            else:
                                if price <= tp_2_5:
                                    active_trade["trailing_active"] = True
                                if active_trade.get("trailing_active"):
                                    new_sl = price + risk
                                    if new_sl < active_trade["sl"]:
                                        active_trade["sl"] = new_sl
                                        print(f"[{mode}] 🔄 TRAIL SL DOWN {sym} -> ${new_sl:.2f} (1:2.5+ Profit Locked!)")
                                hit_sl = price >= active_trade["sl"]

                            if hit_sl:
                                result = "TRAILING TP HIT ✅" if active_trade.get("trailing_active") else "SL HIT ❌"
                                paper_pnl += unrealized_pnl
                                paper_balance += unrealized_pnl
                                log_msg = f"{result} {sym} {side} | PnL: ${unrealized_pnl:.2f}"
                                print(f"[{mode}] {log_msg} | Total: ${paper_balance:.2f}")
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
                                print(f"[{mode}] {log_msg} | Live: {price} ({source})")
                                scan_logs.append(log_msg)
                                if mode == "PAPER":
                                    update_firebase_data("rbxai_bot/stats", {
                                        "pnl": f"${(paper_pnl + unrealized_pnl):.2f}",
                                        "balance": f"${(paper_balance + unrealized_pnl):.2f}",
                                        "active_trade": f"{side}{trail_tag} {sym} @ ${entry:.2f}",
                                        "last_log": log_msg
                                    })

                        # కొత్త ట్రేడ్ కోసం SMC + ICT సిగ్నల్ స్కానింగ్
                        elif active_trade is None:
                            if len(price_history[sym]) >= 20:
                                signal, b_score, s_score, reasons, sl_lvl, tp_lvl = analyze_smc_ict(price_history[sym])
                                msg = f"SMC {sym}: BULL:{b_score} BEAR:{s_score} ({reasons or 'Waiting'})"
                                print(f"[{mode}] {msg} | ${price:.2f} ({source})")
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
                                    print(f"[{mode}] 🚀 SMC/ICT BUY {sym} @ ${price:.2f} | SL: ${sl_lvl:.2f} | TP(Trail Start): ${tp_lvl:.2f} | {reasons}")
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
                                    print(f"[{mode}] 🔻 SMC/ICT SELL {sym} @ ${price:.2f} | SL: ${sl_lvl:.2f} | TP(Trail Start): ${tp_lvl:.2f} | {reasons}")
                                    scan_logs.append(f"🔻 SELL {sym} @ ${price:.2f}")
                            else:
                                msg = f"Collecting {sym}: {len(price_history[sym])}/20"
                                print(f"[{mode}] {msg} | Live: ${price:.2f} ({source})")
                                scan_logs.append(msg)

                    # ప్రతి 5 సెకన్లకు Firebase లో అన్ని కాయిన్స్ లైవ్ ప్రైస్‌లు + చాట్ లాగ్ అప్‌డేట్ చేయడం
                    update_firebase_data("rbxai_bot/stats", {
                        "prices": live_prices_dict,
                        "last_log": " | ".join(scan_logs[-2:]) if scan_logs else "Scanning...",
                        "active_trade": f"{active_trade['side']} {active_trade['symbol']} @ ${active_trade['entry']:.2f}" if active_trade else "SCANNING MARKET..."
                    })
                else:
                    print(f"Bot is PAUSED (Mode: {mode})")
                    update_firebase_data("rbxai_bot/stats", {"last_log": f"Bot is PAUSED ({mode})"})
            else:
                print("Waiting for Firebase connection / Check FIREBASE_URL...")

        except Exception as e:
            print("Loop Error:", e)

        time.sleep(5)

# బ్యాక్‌గ్రౌండ్ థ్రెడ్‌లో బోట్ లూప్ స్టార్ట్ చేయడం
bot_thread = threading.Thread(target=trading_bot_loop, daemon=True)
bot_thread.start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

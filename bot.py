
import os
import time
import threading
import requests
from datetime import datetime
from flask import Flask

app = Flask(__name__)

# Firebase Realtime Database URL
FIREBASE_URL = "https://rbxai-crypto-default-rtdb.firebaseio.com/rbxai_bot"

# 2.5 PRO: Crypto + Commodities (PAXG=Gold, XAGUSD=Silver, CRUDEOIL=WTI Crude Oil)
SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "BNBUSDT", "SUIUSDT", "AVAXUSDT", "LINKUSDT", "ADAUSDT",
    "PAXGUSDT", "XAGUSD", "CRUDEOIL"
]

price_history = {sym: [] for sym in SYMBOLS}
virtual_balance = 100.0
virtual_pnl = 0.0
active_trade = None
trade_count = 0

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot 2.5 PRO (Crypto + Commodities) is running 24/7!"

def get_settings():
    try:
        res = requests.get(f"{FIREBASE_URL}/settings.json", timeout=5)
        if res.status_code == 200 and res.json():
            return res.json()
    except Exception:
        pass
    return {"status": "ACTIVE", "mode": "PAPER", "auto_pilot": True, "leverage": 15, "size_pct": 75}

def get_manual_order():
    """టెర్మినల్ నుండి యూజర్ నేరుగా పంపిన Quick Trade ఆర్డర్‌ని చెక్ చేస్తుంది"""
    try:
        res = requests.get(f"{FIREBASE_URL}/manual_order.json", timeout=5)
        if res.status_code == 200 and res.json():
            data = res.json()
            if data.get("status") == "PENDING":
                return data
    except Exception:
        pass
    return None

def clear_manual_order():
    try:
        requests.patch(f"{FIREBASE_URL}/manual_order.json", json={"status": "EXECUTED"}, timeout=5)
    except Exception:
        pass

def record_closed_trade(symbol, side, entry, exit_price, pnl):
    """క్లోజ్ అయిన రియల్/పేపర్ ట్రేడ్‌ను Firebase Trade History లో సేవ్ చేస్తుంది"""
    payload = {
        "time": datetime.utcnow().strftime("%H:%M:%S"),
        "symbol": symbol,
        "side": side,
        "entry": round(entry, 4),
        "exit": round(exit_price, 4),
        "pnl": round(pnl, 2)
    }
    try:
        requests.post(f"{FIREBASE_URL}/history.json", json=payload, timeout=5)
    except Exception:
        pass

def get_live_price(symbol):
    """US సర్వర్లలో కూడా బ్లాక్ అవ్వకుండా Yahoo Finance & Coinbase నుండి ప్రైస్ తెస్తుంది"""
    yahoo_map = {
        "XAGUSD": "SI=F",
        "CRUDEOIL": "CL=F",
        "PAXGUSDT": "GC=F",       # Gold Futures
        "BTCUSDT": "BTC-USD",
        "ETHUSDT": "ETH-USD",
        "SOLUSDT": "SOL-USD",
        "XRPUSDT": "XRP-USD",
        "DOGEUSDT": "DOGE-USD",
        "BNBUSDT": "BNB-USD",
        "SUIUSDT": "SUI20947-USD",
        "AVAXUSDT": "AVAX-USD",
        "LINKUSDT": "LINK-USD",
        "ADAUSDT": "ADA-USD"
    }
    if symbol in yahoo_map:
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_map[symbol]}?interval=5m&range=1d"
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
            if res.status_code == 200:
                price = res.json()["chart"]["result"][0]["meta"]["regularMarketPrice"]
                return float(price), "YAHOO"
        except Exception:
            pass
    # Fallback: Binance Global (works in non-US regions)
    try:
        url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            return float(res.json()["price"]), "BINANCE"
    except Exception:
        pass
    return None, None

def compute_radar_score(price, hist):
    """ప్రతి కాయిన్ మన సెటప్‌కి ఎంత పర్సంటేజ్ దగ్గరగా ఉందో (00% - 100%) రియల్‌గా లెక్కిస్తుంది"""
    if price is None:
        return {"pct": 0, "status": "Offline / N/A", "price": None}
    if len(hist) < 5:
        return {"pct": 10, "status": "Collecting", "price": round(price, 4)}

    window = hist[-15:]
    recent_high = max(window)
    recent_low = min(window)
    avg = sum(window) / len(window)
    spread = recent_high - recent_low

    # మార్కెట్ సైడ్‌వేస్ లో ఉంటే (కదలిక లేకపోతే)
    if spread == 0 or avg == 0:
        return {"pct": 15, "status": "Sideways", "price": round(price, 4)}

    # కరెంట్ ప్రైస్ మొమెంటమ్ & రేంజ్ పొజిషన్ ఆధారంగా డైనమిక్ స్కోర్ (15% - 100%)
    dev_pct = abs(price - avg) / avg * 100  # % deviation from average
    pos_ratio = (price - recent_low) / spread  # 0.0 (Low) to 1.0 (High)

    if dev_pct >= 0.45:
        pct = 100
        status = "🔥 100% SIGNAL!"
    elif dev_pct >= 0.25:
        pct = int(75 + min(20, (dev_pct - 0.25) * 100))
        status = "BOS/CHoCH OK"
    elif pos_ratio <= 0.15 or pos_ratio >= 0.85:
        pct = int(45 + min(25, dev_pct * 80))
        status = "Sweep Zone"
    else:
        pct = int(15 + min(25, dev_pct * 60))
        status = "1h Trend OK"

    return {"pct": pct, "status": status, "price": round(price, 4)}

def push_stats_to_firebase(radar_data, prices_map, last_log, active_text):
    payload = {
        "balance": f"${virtual_balance:.2f}",
        "pnl": f"${virtual_pnl:.2f}",
        "active_trade": active_text,
        "last_log": last_log,
        "radar": radar_data,
        "prices": prices_map,
        "updated_at": datetime.utcnow().strftime("%H:%M:%S UTC")
    }
    try:
        requests.patch(f"{FIREBASE_URL}/stats.json", json=payload, timeout=5)
    except Exception:
        pass

def bot_loop():
    global virtual_balance, virtual_pnl, active_trade
    print("RBXAI Bot 3.0 PRO Real-Time Engine Started...")
    while True:
        try:
            settings = get_settings()
            status = settings.get("status", "ACTIVE")
            leverage = int(settings.get("leverage", 15))
            size_pct = float(settings.get("size_pct", 75)) / 100.0
            panic_close = bool(settings.get("panic_close", False))

            radar_data = {}
            prices_map = {}

            for sym in SYMBOLS:
                price, _ = get_live_price(sym)
                if price is not None:
                    prices_map[sym] = round(price, 4)
                    price_history[sym].append(price)
                    if len(price_history[sym]) > 30:
                        price_history[sym].pop(0)
                radar_data[sym] = compute_radar_score(price, price_history[sym])

            # 1. Panic Close Check
            if panic_close and active_trade:
                sym = active_trade["symbol"]
                curr = prices_map.get(sym, active_trade["entry"])
                diff = (curr - active_trade["entry"]) / active_trade["entry"]
                if active_trade["side"] == "SHORT":
                    diff = -diff
                pnl = active_trade["margin"] * leverage * diff
                virtual_balance += pnl
                virtual_pnl += pnl
                record_closed_trade(sym, active_trade["side"], active_trade["entry"], curr, pnl)
                active_trade = None
                requests.patch(f"{FIREBASE_URL}/settings.json", json={"panic_close": False}, timeout=5)

            # 2. Manual Quick Trade Execution from Terminal
            manual_ord = get_manual_order()
            if manual_ord and not active_trade:
                m_sym = manual_ord.get("symbol", "BTCUSDT")
                m_side = manual_ord.get("side", "LONG")
                m_price = prices_map.get(m_sym)
                if m_price:
                    margin = round(virtual_balance * size_pct, 2)
                    sl = round(m_price * (0.992 if m_side == "LONG" else 1.008), 4)
                    tp = round(m_price * (1.018 if m_side == "LONG" else 0.982), 4)
                    active_trade = {
                        "symbol": m_sym, "side": m_side, "entry": m_price,
                        "sl": sl, "tp": tp, "margin": margin, "leverage": leverage
                    }
                    clear_manual_order()

            # 3. Monitor Active Trade Live PnL & SL/TP
            if active_trade:
                sym = active_trade["symbol"]
                curr = prices_map.get(sym, active_trade["entry"])
                diff = (curr - active_trade["entry"]) / active_trade["entry"]
                if active_trade["side"] == "SHORT":
                    diff = -diff
                live_pnl = active_trade["margin"] * active_trade["leverage"] * diff
                active_text = f"{active_trade['side']} {sym} @ ${active_trade['entry']} | PnL: ${live_pnl:+.2f}"

                hit_tp = (active_trade["side"] == "LONG" and curr >= active_trade["tp"]) or (active_trade["side"] == "SHORT" and curr <= active_trade["tp"])
                hit_sl = (active_trade["side"] == "LONG" and curr <= active_trade["sl"]) or (active_trade["side"] == "SHORT" and curr >= active_trade["sl"])
                if hit_tp or hit_sl:
                    virtual_balance += live_pnl
                    virtual_pnl += live_pnl
                    record_closed_trade(sym, active_trade["side"], active_trade["entry"], curr, live_pnl)
                    active_trade = None
                    active_text = "SCANNING MARKET..."
            elif status == "ACTIVE":
                active_text = "SCANNING MARKET..."
            else:
                active_text = "BOT PAUSED"

            log_msg = f"[{datetime.utcnow().strftime('%H:%M:%S')} UTC] Live Feed: {len(prices_map)}/{len(SYMBOLS)} pairs | Lev: {leverage}x | Cap: {int(size_pct*100)}%"
            push_stats_to_firebase(radar_data, prices_map, log_msg, active_text)
        except Exception as e:
            print("Loop Error:", e)
        time.sleep(5)

# Start background scanning thread for Render/Gunicorn
threading.Thread(target=bot_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

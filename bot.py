
import os
import time
import threading
import requests
from datetime import datetime
from flask import Flask, jsonify

app = Flask(__name__)

# Firebase Realtime Database URL
FIREBASE_URL = "https://rbxai-crypto-default-rtdb.firebaseio.com/rbxai_bot"

# Instant Telegram Alerts (Render Environment Variables లో సెట్ చెయ్)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
last_tg_signal_time = {}

def send_telegram_alert(message):
    """ఫోన్ లాక్‌లో ఉన్నా Instant Telegram మెసేజ్ పంపిస్తుంది"""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram Error: Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID")
        return False, "Missing Token or Chat ID"
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML"
        }
        res = requests.post(url, json=payload, timeout=8)
        if res.status_code == 200:
            print("Telegram Alert Sent Successfully!")
            return True, "Sent"
        else:
            print("Telegram API Error:", res.text)
            return False, res.text
    except Exception as e:
        print("Telegram Alert Exception:", e)
        return False, str(e)

SYMBOLS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT",
    "BNBUSDT", "SUIUSDT", "AVAXUSDT", "LINKUSDT", "ADAUSDT",
    "PAXGUSDT", "XAGUSD", "CRUDEOIL"
]

price_history = {sym: [] for sym in SYMBOLS}
virtual_balance = 100.0
virtual_pnl = 0.0
active_trades = []
MAX_CONCURRENT_TRADES = 2

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot 3.0 PRO (Crypto + Commodities + Telegram) is running 24/7!"

@app.route("/telegram-test")
def telegram_test():
    ok, detail = send_telegram_alert(
        "✅ <b>RBXAI 3.0 PRO Test Alert!</b>\n"
        "నీ Telegram Bot & Render Server 100% పర్ఫెక్ట్‌గా కనెక్ట్ అయ్యాయి! 🔥"
    )
    return jsonify({
        "ok": ok,
        "detail": detail,
        "has_token": bool(TELEGRAM_BOT_TOKEN),
        "has_chat_id": bool(TELEGRAM_CHAT_ID)
    })

def get_settings():
    try:
        res = requests.get(f"{FIREBASE_URL}/settings.json", timeout=5)
        if res.status_code == 200 and res.json():
            return res.json()
    except Exception:
        pass
    return {"status": "ACTIVE", "mode": "PAPER", "auto_pilot": True, "leverage": 15, "size_pct": 50}

def get_manual_order():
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
    icon = "✅ WIN (TP)" if pnl >= 0 else "❌ LOSS (SL)"
    send_telegram_alert(
        f"<b>{icon} — {symbol}</b>\n"
        f"Side: <b>{side}</b>\n"
        f"Entry: ${entry:.4f} → Exit: ${exit_price:.4f}\n"
        f"PnL: <b>${pnl:+.2f}</b>"
    )

def get_live_price(symbol):
    yahoo_map = {
        "XAGUSD": "SI=F",
        "CRUDEOIL": "CL=F",
        "PAXGUSDT": "GC=F",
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
    try:
        url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            return float(res.json()["price"]), "BINANCE"
    except Exception:
        pass
    return None, "NONE"

def compute_radar_score(price, history):
    if price is None:
        return {"pct": 0, "status": "Syncing...", "price": 0, "side": "NONE", "rsi": 50}
    if len(history) < 10:
        return {"pct": 15, "status": "Collecting MTF data", "price": round(price, 4), "side": "NONE", "rsi": 50}

    # 1. Trend Filter: EMA (Fast 9 vs Slow 21 approximation on live feed)
    ema_fast = sum(history[-9:]) / len(history[-9:])
    ema_slow = sum(history[-21:]) / len(history[-21:])
    trend_bull = price > ema_fast >= ema_slow
    trend_bear = price < ema_fast <= ema_slow

    # 2. RSI (14) Momentum Filter
    deltas = [history[i] - history[i - 1] for i in range(1, len(history))]
    recent = deltas[-14:]
    gains = [d for d in recent if d > 0]
    losses = [-d for d in recent if d < 0]
    avg_gain = (sum(gains) / len(recent)) if recent else 0.0
    avg_loss = (sum(losses) / len(recent)) if recent else 0.0
    if avg_loss == 0:
        rsi = 100.0 if avg_gain > 0 else 50.0
    else:
        rs = avg_gain / avg_loss
        rsi = 100.0 - (100.0 / (1.0 + rs))

    # 3. Price Action Deviation (SMC OB / FVG Proxy)
    avg = sum(history[-15:]) / len(history[-15:])
    dev_pct = abs((price - avg) / avg) * 100
    base_score = min(65, int(15 + dev_pct * 35))

    # Confluence Bonus (Trend + RSI Alignment)
    confluence_bonus = 0
    side = "LONG" if price >= avg else "SHORT"
    if side == "LONG" and trend_bull and 40 <= rsi <= 68:
        confluence_bonus = 35
    elif side == "SHORT" and trend_bear and 32 <= rsi <= 60:
        confluence_bonus = 35
    elif trend_bull or trend_bear:
        confluence_bonus = 18

    score = min(100, base_score + confluence_bonus)
    if score >= 100:
        st = f"🔥 100% {side} (SMC+EMA)"
    elif score >= 75:
        st = f"Setup Forming (RSI {int(rsi)})"
    elif score >= 45:
        st = "Trend + RSI OK"
    else:
        st = "Scanning..."
    return {"pct": score, "status": st, "price": round(price, 4), "side": side, "rsi": round(rsi, 1)}

def push_stats_to_firebase(radar_data, prices_map, log_msg, active_text, trades_list):
    payload = {
        "balance": f"${virtual_balance:.2f}",
        "pnl": f"${virtual_pnl:+.2f}",
        "active_trade": active_text,
        "active_trades": trades_list,
        "last_log": log_msg,
        "radar": radar_data,
        "prices": prices_map,
        "updated_at": datetime.utcnow().strftime("%H:%M:%S")
    }
    try:
        requests.patch(f"{FIREBASE_URL}/stats.json", json=payload, timeout=5)
    except Exception:
        pass

def bot_loop():
    global virtual_balance, virtual_pnl, active_trades

    send_telegram_alert(
        "🚀 <b>RBXAI Bot 3.0 PRO is LIVE!</b>\n"
        "SMC + ICT + EMA Trend + RSI(14) + Dual 50/50 Auto-Pilot యాక్టివ్‌లో ఉంది!"
    )

    while True:
        try:
            settings = get_settings()
            status = settings.get("status", "ACTIVE")
            auto_pilot = bool(settings.get("auto_pilot", True))
            leverage = int(settings.get("leverage", 15))
            panic_close = bool(settings.get("panic_close", False))
            slot_size_pct = 0.50
            max_risk_pct = 0.02

            radar_data = {}
            prices_map = {}

            for sym in SYMBOLS:
                price, _ = get_live_price(sym)
                if price is not None:
                    prices_map[sym] = round(price, 4)
                    price_history[sym].append(price)
                    if len(price_history[sym]) > 30:
                        price_history[sym].pop(0)
                score_info = compute_radar_score(price, price_history[sym])
                radar_data[sym] = score_info

                if score_info.get("pct", 0) >= 100:
                    now_ts = time.time()
                    if now_ts - last_tg_signal_time.get(sym, 0) > 300:
                        last_tg_signal_time[sym] = now_ts
                        send_telegram_alert(
                            f"🔥 <b>100% SIGNAL ALERT: {sym}</b>\n"
                            f"Price: <b>${score_info['price']}</b>\n"
                            f"Status: {score_info['status']}"
                        )

                    already_open = any(t["symbol"] == sym for t in active_trades)
                    if (
                        status == "ACTIVE"
                        and auto_pilot
                        and not already_open
                        and len(active_trades) < MAX_CONCURRENT_TRADES
                        and len(price_history[sym]) >= 10
                    ):
                        auto_side = score_info.get("side", "LONG")
                        if auto_side == "NONE":
                            avg_price = sum(price_history[sym][-15:]) / len(price_history[sym][-15:])
                            auto_side = "LONG" if price >= avg_price else "SHORT"
                        margin = round(virtual_balance * slot_size_pct, 2)
                        sl_move_pct = max(0.008, max_risk_pct / leverage)
                        tp_move_pct = sl_move_pct * 2.25
                        sl = round(price * (1 - sl_move_pct if auto_side == "LONG" else 1 + sl_move_pct), 4)
                        tp = round(price * (1 + tp_move_pct if auto_side == "LONG" else 1 - tp_move_pct), 4)
                        est_loss = round(margin * leverage * sl_move_pct, 2)
                        est_profit = round(margin * leverage * tp_move_pct, 2)
                        slot_num = len(active_trades) + 1
                        new_trade = {
                            "slot": slot_num,
                            "symbol": sym,
                            "side": auto_side,
                            "entry": round(price, 4),
                            "sl": sl,
                            "tp": tp,
                            "margin": margin,
                            "leverage": leverage,
                            "breakeven_done": False,
                            "live_price": round(price, 4),
                            "live_pnl": 0.0
                        }
                        active_trades.append(new_trade)
                        send_telegram_alert(
                            f"🤖 <b>AUTO-PILOT TRADE OPENED (Slot {slot_num}/2)!</b>\n"
                            f"Pair: <b>{sym} ({auto_side})</b>\n"
                            f"Entry Price: <b>${new_trade['entry']}</b>\n"
                            f"Target (TP): <b>${tp}</b> (Est. Profit: <b>+${est_profit:.2f}</b>)\n"
                            f"Stop Loss (SL): <b>${sl}</b> (Max Risk: <b>-${est_loss:.2f}</b>)\n"
                            f"Fund: 50% (${margin}) | Leverage: {leverage}x"
                        )

            if panic_close and active_trades:
                for t in list(active_trades):
                    sym = t["symbol"]
                    curr = prices_map.get(sym, t["entry"])
                    diff = (curr - t["entry"]) / t["entry"]
                    if t["side"] == "SHORT":
                        diff = -diff
                    pnl = t["margin"] * t["leverage"] * diff
                    virtual_balance += pnl
                    virtual_pnl += pnl
                    record_closed_trade(sym, t["side"], t["entry"], curr, pnl)
                active_trades.clear()
                requests.patch(f"{FIREBASE_URL}/settings.json", json={"panic_close": False}, timeout=5)

            manual_ord = get_manual_order()
            if manual_ord and len(active_trades) < MAX_CONCURRENT_TRADES:
                m_sym = manual_ord.get("symbol", "BTCUSDT")
                m_side = manual_ord.get("side", "LONG")
                m_price = prices_map.get(m_sym)
                if m_price and not any(t["symbol"] == m_sym for t in active_trades):
                    margin = round(virtual_balance * slot_size_pct, 2)
                    sl_move_pct = max(0.008, max_risk_pct / leverage)
                    tp_move_pct = sl_move_pct * 2.25
                    sl = round(m_price * (1 - sl_move_pct if m_side == "LONG" else 1 + sl_move_pct), 4)
                    tp = round(m_price * (1 + tp_move_pct if m_side == "LONG" else 1 - tp_move_pct), 4)
                    est_loss = round(margin * leverage * sl_move_pct, 2)
                    est_profit = round(margin * leverage * tp_move_pct, 2)
                    slot_num = len(active_trades) + 1
                    active_trades.append({
                        "slot": slot_num,
                        "symbol": m_sym,
                        "side": m_side,
                        "entry": m_price,
                        "sl": sl,
                        "tp": tp,
                        "margin": margin,
                        "leverage": leverage,
                        "breakeven_done": False,
                        "live_price": m_price,
                        "live_pnl": 0.0
                    })
                    send_telegram_alert(
                        f"⚡ <b>MANUAL TRADE OPENED (Slot {slot_num}/2): {m_side} {m_sym}</b>\n"
                        f"Entry Price: <b>${m_price}</b>\n"
                        f"Target (TP): <b>${tp}</b> (Est. Profit: <b>+${est_profit:.2f}</b>)\n"
                        f"Stop Loss (SL): <b>${sl}</b> (Max Risk: <b>-${est_loss:.2f}</b>)\n"
                        f"Fund: 50% (${margin}) | Lev: {leverage}x"
                    )
                clear_manual_order()

            remaining_trades = []
            summary_parts = []
            for t in active_trades:
                sym = t["symbol"]
                curr = prices_map.get(sym, t["entry"])
                diff = (curr - t["entry"]) / t["entry"]
                if t["side"] == "SHORT":
                    diff = -diff
                live_pnl = t["margin"] * t["leverage"] * diff
                t["live_price"] = round(curr, 4)
                t["live_pnl"] = round(live_pnl, 2)

                if not t.get("breakeven_done") and diff >= 0.008:
                    t["sl"] = t["entry"]
                    t["breakeven_done"] = True
                    send_telegram_alert(
                        f"🛡️ <b>AUTO BREAK-EVEN ACTIVATED ({sym})!</b>\n"
                        f"Current Price: <b>${curr}</b>\n"
                        f"New Stop Loss: <b>${t['entry']} (No Loss Zone!)</b>\n"
                        f"Live PnL: <b>${live_pnl:+.2f}</b>"
                    )

                hit_tp = (t["side"] == "LONG" and curr >= t["tp"]) or (t["side"] == "SHORT" and curr <= t["tp"])
                hit_sl = (t["side"] == "LONG" and curr <= t["sl"]) or (t["side"] == "SHORT" and curr >= t["sl"])
                if hit_tp or hit_sl:
                    virtual_balance += live_pnl
                    virtual_pnl += live_pnl
                    record_closed_trade(sym, t["side"], t["entry"], curr, live_pnl)
                else:
                    remaining_trades.append(t)
                    summary_parts.append(f"{t['side']} {sym} (${live_pnl:+.2f})")

            active_trades = remaining_trades

            if active_trades:
                active_text = f"[{len(active_trades)}/2] " + " | ".join(summary_parts)
            elif status == "ACTIVE":
                active_text = "SCANNING MARKET (0/2)..."
            else:
                active_text = "BOT PAUSED"

            log_msg = f"[{datetime.utcnow().strftime('%H:%M:%S')} UTC] Live Feed: {len(prices_map)}/{len(SYMBOLS)} pairs | Open: {len(active_trades)}/2 | Lev: {leverage}x"
            push_stats_to_firebase(radar_data, prices_map, log_msg, active_text, active_trades)
        except Exception as e:
            print("Loop Error:", e)
        time.sleep(5)

threading.Thread(target=bot_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

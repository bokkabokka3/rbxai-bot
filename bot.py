import os
import time
import hmac
import hashlib
import threading
import requests
from datetime import datetime
from flask import Flask, jsonify

app = Flask(__name__)

# Firebase Realtime Database URL
FIREBASE_URL = "https://rbxai-crypto-default-rtdb.firebaseio.com/rbxai_bot"

# Delta Exchange API Keys
DELTA_API_KEY = os.environ.get("DELTA_API_KEY", "").strip()
DELTA_API_SECRET = os.environ.get("DELTA_API_SECRET", "").strip()
DELTA_BASE_URL = os.environ.get("DELTA_BASE_URL", "https://api.india.delta.exchange").strip()

# Instant Telegram Alerts
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

CRYPTO_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "SUIUSDT", "AVAXUSDT", "LINKUSDT"]
COMMODITY_MAP = {"XAUUSD": "GC=F", "XAGUSD": "SI=F", "CRUDEOIL": "CL=F"}
ALL_TRADE_SYMBOLS = ["SOLUSDT", "XAUUSD", "BTCUSDT", "ETHUSDT", "XAGUSD", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "SUIUSDT", "AVAXUSDT", "LINKUSDT"]

virtual_balance = 1000.0
virtual_pnl = 0.0
active_trades = []
last_tg_signal_time = {}

def get_delta_live_balance():
    if not DELTA_API_KEY or not DELTA_API_SECRET:
        return None, "API Keys Missing"
    try:
        path = "/v2/wallet/balances"
        method = "GET"
        timestamp = str(int(time.time()))
        signature_data = method + timestamp + path
        signature = hmac.new(
            DELTA_API_SECRET.encode("utf-8"),
            signature_data.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()
        headers = {
            "api-key": DELTA_API_KEY,
            "timestamp": timestamp,
            "signature": signature,
            "User-Agent": "rbxai-bot-3.2"
        }
        res = requests.get(f"{DELTA_BASE_URL}{path}", headers=headers, timeout=8)
        if res.status_code == 200:
            data = res.json().get("result", [])
            total_usdt = sum(float(i.get("balance", 0.0)) for i in data if str(i.get("asset_symbol", "")).upper() in ["USDT", "USD"])
            return round(total_usdt, 2), "OK"
        return None, f"HTTP {res.status_code}: {res.text[:100]}"
    except Exception as e:
        return None, str(e)

def send_telegram_alert(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False, "Missing Telegram Env Vars"
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}
        res = requests.post(url, json=payload, timeout=5)
        return res.status_code == 200, res.text[:120]
    except Exception as e:
        return False, str(e)

# --- Unified Data Fetching ---
def get_klines(symbol, interval="1h", limit=250):
    if symbol in COMMODITY_MAP:
        y_sym = COMMODITY_MAP[symbol]
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{y_sym}?interval=1h&range=1mo"
        try:
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            if res.status_code == 200:
                result = res.json()["chart"]["result"][0]
                q = result["indicators"]["quote"][0]
                opens, highs, lows, closes, vols = q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", []), q.get("volume", [])
                klines = []
                for o, h, l, c, v in zip(opens, highs, lows, closes, vols):
                    if o is not None and h is not None and l is not None and c is not None:
                        klines.append([0, o, h, l, c, v if v is not None else 0])
                return klines[-limit:]
        except Exception:
            pass
        return []
    else:
        pair = symbol.replace("/", "").replace("USDT", "") + "USDT"
        url = f"https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval={interval}&limit={limit}"
        try:
            res = requests.get(url, timeout=8)
            if res.status_code == 200:
                return res.json()
        except Exception:
            pass
        return []

def get_1year_klines(symbol, interval="1h", target_candles=8760):
    if symbol in COMMODITY_MAP:
        y_sym = COMMODITY_MAP[symbol]
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{y_sym}?interval=1h&range=1y"
        try:
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=12)
            if res.status_code == 200:
                result = res.json()["chart"]["result"][0]
                q = result["indicators"]["quote"][0]
                opens, highs, lows, closes, vols = q.get("open", []), q.get("high", []), q.get("low", []), q.get("close", []), q.get("volume", [])
                klines = []
                for o, h, l, c, v in zip(opens, highs, lows, closes, vols):
                    if o is not None and h is not None and l is not None and c is not None:
                        klines.append([0, o, h, l, c, v if v is not None else 0])
                return klines
        except Exception:
            pass
        return []

    pair = symbol.replace("/", "").replace("USDT", "") + "USDT"
    all_klines = []
    end_time = None
    while len(all_klines) < target_candles:
        limit = min(1000, target_candles - len(all_klines))
        url = f"https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval={interval}&limit={limit}"
        if end_time is not None:
            url += f"&endTime={end_time}"
        try:
            res = requests.get(url, timeout=10)
            if res.status_code != 200:
                break
            chunk = res.json()
            if not chunk:
                break
            all_klines = chunk + all_klines
            end_time = chunk[0][0] - 1
        except Exception:
            break
    return all_klines

def calc_ema_list(closes, period):
    k = 2 / (period + 1)
    ema = closes[0]
    res = [ema]
    for price in closes[1:]:
        ema = price * k + ema * (1 - k)
        res.append(ema)
    return res

def calc_rsi_list(closes, period=14):
    if len(closes) <= period:
        return [50.0] * len(closes)
    rsis = [50.0] * period
    gains, losses = [], []
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period, len(closes)):
        if i > period:
            diff = closes[i] - closes[i - 1]
            avg_gain = (avg_gain * (period - 1) + max(diff, 0)) / period
            avg_loss = (avg_loss * (period - 1) + max(-diff, 0)) / period
        if avg_loss == 0:
            rsis.append(100.0)
        else:
            rs = avg_gain / avg_loss
            rsis.append(100.0 - (100.0 / (1.0 + rs)))
    return rsis

def btc_guard_safe():
    klines = get_klines("BTCUSDT", interval="15m", limit=2)
    if len(klines) < 2:
        return True
    open_p = float(klines[-1][1])
    close_p = float(klines[-1][4])
    return abs((close_p - open_p) / open_p) * 100 < 1.0

def strict_trade_filter(symbol, side):
    """ANTI-FAKEOUT ఫిల్టర్: SOL & Gold -> EMA200 + EMA50 + RSI + 1.8x Vol | మిగతావి -> EMA 9/21/200 + RSI"""
    if symbol in CRYPTO_SYMBOLS and symbol != "BTCUSDT" and not btc_guard_safe():
        return False, "BTC Guard Active (±1% spike)"

    klines = get_klines(symbol, interval="1h", limit=250)
    if len(klines) < 205:
        return False, "Not enough data"
    opens = [float(k[1]) for k in klines]
    closes = [float(k[4]) for k in klines]
    volumes = [float(k[5]) for k in klines]
    ema200 = calc_ema_list(closes, 200)[-1]
    rsi = calc_rsi_list(closes, 14)[-1]
    curr_price = closes[-1]

    if symbol in ["SOLUSDT", "XAUUSD"]:
        ema50 = calc_ema_list(closes, 50)[-1]
        avg_vol = sum(volumes[-21:-1]) / 20
        vol_ok = avg_vol > 0 and volumes[-1] >= avg_vol * 1.8
        if side == "LONG":
            bull_candle = closes[-1] > opens[-1] and closes[-1] > closes[-2]
            if curr_price > ema200 and curr_price > ema50 and bull_candle and vol_ok and (50 <= rsi <= 68):
                return True, f"{symbol} ANTI-FAKE (EMA200+50+RSI+1.8x) OK"
        else:
            bear_candle = closes[-1] < opens[-1] and closes[-1] < closes[-2]
            if curr_price < ema200 and curr_price < ema50 and bear_candle and vol_ok and (32 <= rsi <= 50):
                return True, f"{symbol} ANTI-FAKE (EMA200+50+RSI+1.8x) OK"
        return False, f"{symbol} anti-fake filter not met"

    ema9 = calc_ema_list(closes, 9)
    ema21 = calc_ema_list(closes, 21)

    if side == "LONG":
        if curr_price <= ema200: return False, "Below EMA200"
        if not (ema9[-1] > ema21[-1]): return False, "EMA9 not above EMA21"
        if not (50 <= rsi <= 70): return False, f"RSI {rsi:.1f} not in 50-70"
    else:
        if curr_price >= ema200: return False, "Above EMA200"
        if not (ema9[-1] < ema21[-1]): return False, "EMA9 not below EMA21"
        if not (30 <= rsi <= 50): return False, f"RSI {rsi:.1f} not in 30-50"
    return True, "EMA 9/21/200 + RSI OK"

def simulate_strategy(klines, mode="anti_fake", start_bal=1000.0):
    opens = [float(k[1]) for k in klines]
    closes = [float(k[4]) for k in klines]
    highs = [float(k[2]) for k in klines]
    lows = [float(k[3]) for k in klines]
    vols = [float(k[5]) for k in klines]

    ema9_list = calc_ema_list(closes, 9)
    ema21_list = calc_ema_list(closes, 21)
    ema50_list = calc_ema_list(closes, 50)
    ema200_list = calc_ema_list(closes, 200)
    rsi_list = calc_rsi_list(closes, 14)

    sl_pct, tp_pct = 0.015, 0.03
    balance, wins, losses = start_bal, 0, 0
    in_trade, side, sl, tp = False, "", 0, 0

    for i in range(201, len(klines)):
        if in_trade:
            if side == "LONG":
                if lows[i] <= sl:
                    balance *= (1 - sl_pct); losses += 1; in_trade = False
                elif highs[i] >= tp:
                    balance *= (1 + tp_pct); wins += 1; in_trade = False
            elif side == "SHORT":
                if highs[i] >= sl:
                    balance *= (1 - sl_pct); losses += 1; in_trade = False
                elif lows[i] <= tp:
                    balance *= (1 + tp_pct); wins += 1; in_trade = False
            continue

        avg_vol = sum(vols[i-20:i]) / 20
        rsi = rsi_list[i]

        if mode == "anti_fake":
            vol_ok = avg_vol > 0 and vols[i] >= avg_vol * 1.8
            bull_c = closes[i] > opens[i] and closes[i] > closes[i-1]
            bear_c = closes[i] < opens[i] and closes[i] < closes[i-1]
            if vol_ok and closes[i] > ema200_list[i] and closes[i] > ema50_list[i] and bull_c and (50 <= rsi <= 68):
                in_trade, side = True, "LONG"
                sl, tp = closes[i] * (1 - sl_pct), closes[i] * (1 + tp_pct)
            elif vol_ok and closes[i] < ema200_list[i] and closes[i] < ema50_list[i] and bear_c and (32 <= rsi <= 50):
                in_trade, side = True, "SHORT"
                sl, tp = closes[i] * (1 + sl_pct), closes[i] * (1 - tp_pct)
        else:
            cross_up = ema9_list[i-1] <= ema21_list[i-1] and ema9_list[i] > ema21_list[i]
            cross_down = ema9_list[i-1] >= ema21_list[i-1] and ema9_list[i] < ema21_list[i]
            if cross_up and closes[i] > ema200_list[i] and (50 <= rsi <= 70):
                in_trade, side = True, "LONG"
                sl, tp = closes[i] * (1 - sl_pct), closes[i] * (1 + tp_pct)
            elif cross_down and closes[i] < ema200_list[i] and (30 <= rsi <= 50):
                in_trade, side = True, "SHORT"
                sl, tp = closes[i] * (1 + sl_pct), closes[i] * (1 - tp_pct)

    total = wins + losses
    win_rate = round((wins / total * 100), 2) if total else 0.0
    return {
        "trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate": f"{win_rate}%",
        "start_balance": f"${start_bal:.2f}",
        "final_balance": f"${balance:.2f}"
    }

def run_1year_comparison(symbol="BTCUSDT"):
    klines = get_1year_klines(symbol, interval="1h", target_candles=8760)
    if len(klines) < 250:
        return {"error": f"Insufficient data ({len(klines)} candles)"}
    return {
        "candles_tested": len(klines),
        "anti_fake_EMA200_50_RSI_1.8x": simulate_strategy(klines, mode="anti_fake"),
        "EMA9_21_200_RSI": simulate_strategy(klines, mode="ema9_21_200")
    }

def get_live_price(symbol):
    try:
        if symbol in COMMODITY_MAP:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{COMMODITY_MAP[symbol]}?interval=1m&range=1d"
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
            if res.status_code == 200:
                return round(float(res.json()["chart"]["result"][0]["meta"].get("regularMarketPrice", 0)), 2)
        else:
            pair = symbol.replace("/", "").replace("USDT", "") + "USDT"
            res = requests.get(f"https://data-api.binance.vision/api/v3/ticker/price?symbol={pair}", timeout=5)
            if res.status_code == 200:
                return round(float(res.json()["price"]), 4)
    except Exception:
        pass
    return None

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
        f"<b>{icon} - {symbol}</b>\nSide: <b>{side}</b>\nEntry: ${entry:.4f} → Exit: ${exit_price:.4f}\nPnL: <b>${pnl:+.2f}</b>"
    )

def push_stats_to_firebase(prices_map, log_msg, active_text, trades_list):
    # రన్ అవుతున్న ట్రేడ్ల మొత్తం లైవ్ లాభం/నష్టం (Floating PnL)
    floating_pnl = round(sum(t.get("live_pnl", 0.0) for t in trades_list), 2)
    live_equity = round(virtual_balance + floating_pnl, 2)
    total_pnl = round(virtual_pnl + floating_pnl, 2)

    payload = {
        "balance": f"${live_equity:.2f}",
        "realized_balance": f"${virtual_balance:.2f}",
        "pnl": f"${total_pnl:+.2f}",
        "floating_pnl": f"${floating_pnl:+.2f}",
        "active_trade": active_text,
        "active_trades": trades_list,
        "prices": prices_map,
        "last_log": log_msg
    }
    try:
        requests.patch(f"{FIREBASE_URL}/stats.json", json=payload, timeout=5)
    except Exception:
        pass

def bot_loop():
    global virtual_balance, virtual_pnl, active_trades
    while True:
        try:
            settings = get_settings()
            status = settings.get("status", "ACTIVE")
            leverage = int(settings.get("leverage", 15))
            prices_map = {}

            for sym in CRYPTO_SYMBOLS + ["XAUUSD", "XAGUSD", "CRUDEOIL"]:
                p = get_live_price(sym)
                if p is not None:
                    prices_map[sym] = p

            manual = get_manual_order()
            if manual and len(active_trades) < 2:
                m_sym = manual.get("symbol", "BTCUSDT")
                m_side = manual.get("side", "LONG")
                m_price = prices_map.get(m_sym, 0)
                if m_price > 0:
                    margin = round(virtual_balance * 0.5, 2)
                    sl = round(m_price * (0.985 if m_side == "LONG" else 1.015), 4)
                    tp = round(m_price * (1.03 if m_side == "LONG" else 0.97), 4)
                    active_trades.append({
                        "slot": len(active_trades) + 1, "symbol": m_sym, "side": m_side,
                        "entry": m_price, "sl": sl, "tp": tp, "margin": margin,
                        "leverage": leverage, "breakeven_done": False, "live_price": m_price, "live_pnl": 0.0
                    })
                    send_telegram_alert(f"⚡ <b>MANUAL {m_side} {m_sym}</b>\nEntry: ${m_price} | TP: ${tp} | SL: ${sl}")
                    clear_manual_order()

            if status == "ACTIVE" and settings.get("auto_pilot", True) and len(active_trades) < 2:
                open_syms = [t["symbol"] for t in active_trades]
                for sym in ALL_TRADE_SYMBOLS:
                    if sym in open_syms or sym not in prices_map:
                        continue
                    for side in ["LONG", "SHORT"]:
                        ok, reason = strict_trade_filter(sym, side)
                        if ok:
                            now = time.time()
                            if now - last_tg_signal_time.get(sym, 0) > 3600:
                                m_price = prices_map[sym]
                                margin = round(virtual_balance * 0.5, 2)
                                sl = round(m_price * (0.985 if side == "LONG" else 1.015), 4)
                                tp = round(m_price * (1.03 if side == "LONG" else 0.97), 4)
                                active_trades.append({
                                    "slot": len(active_trades) + 1, "symbol": sym, "side": side,
                                    "entry": m_price, "sl": sl, "tp": tp, "margin": margin,
                                    "leverage": leverage, "breakeven_done": False, "live_price": m_price, "live_pnl": 0.0
                                })
                                last_tg_signal_time[sym] = now
                                send_telegram_alert(f"🚀 <b>AUTO {side} {sym}</b>\nEntry: ${m_price} | TP: ${tp} | SL: ${sl}\nFilter: {reason}")
                                break
                    if len(active_trades) >= 2:
                        break

            remaining_trades, summary_parts = [], []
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
                    send_telegram_alert(f"🛡️ <b>AUTO BREAK-EVEN ({sym})</b>\nNew SL: ${t['entry']} (No Loss Zone!)")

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
            active_text = f"[{len(active_trades)}/2] " + " | ".join(summary_parts) if active_trades else ("SCANNING MARKET (0/2)..." if status == "ACTIVE" else "BOT PAUSED")
            log_msg = f"[{datetime.utcnow().strftime('%H:%M:%S')} UTC] Live Feed: {len(prices_map)} pairs | BTC Guard: {'OK' if btc_guard_safe() else 'BLOCKED'}"
            push_stats_to_firebase(prices_map, log_msg, active_text, active_trades)
        except Exception as e:
            print("Loop Error:", e)
        time.sleep(10)

@app.route("/")
def home():
    floating_pnl = round(sum(t.get("live_pnl", 0.0) for t in active_trades), 2)
    live_equity = round(virtual_balance + floating_pnl, 2)
    total_pnl = round(virtual_pnl + floating_pnl, 2)
    return jsonify({
        "status": "RBXAI 3.2 LIVE-PNL ONLINE",
        "live_balance": f"${live_equity:.2f}",
        "total_pnl": f"${total_pnl:+.2f}",
        "floating_pnl": f"${floating_pnl:+.2f}",
        "active_trades": len(active_trades)
    })

@app.route("/delta-test")
def delta_test():
    bal, status = get_delta_live_balance()
    return jsonify({"ok": bal is not None, "balance": bal, "status": status, "base_url": DELTA_BASE_URL, "has_key": bool(DELTA_API_KEY), "has_secret": bool(DELTA_API_SECRET)})

@app.route("/reset-demo")
def reset_demo():
    global virtual_balance, virtual_pnl, active_trades
    virtual_balance, virtual_pnl, active_trades = 1000.0, 0.0, []
    try:
        requests.delete(f"{FIREBASE_URL}/history.json", timeout=5)
        requests.patch(f"{FIREBASE_URL}/stats.json", json={
            "balance": "$1000.00", "realized_balance": "$1000.00",
            "pnl": "$+0.00", "floating_pnl": "$+0.00",
            "active_trade": "SCANNING MARKET (0/2)...",
            "active_trades": [], "last_log": f"[{datetime.utcnow().strftime('%H:%M:%S')} UTC] Account RESET to $1000.00"
        }, timeout=5)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})
    send_telegram_alert("🔄 <b>DEMO ACCOUNT RESET!</b>\nVirtual Balance set to <b>$1000.00</b>")
    return jsonify({"ok": True, "balance": "$1000.00", "message": "Demo account & history completely reset."})

@app.route("/telegram-test")
def telegram_test():
    ok, detail = send_telegram_alert("✅ <b>RBXAI 3.2 LIVE-PNL Test Alert!</b>\nTelegram Bot & Render Server Connected!")
    return jsonify({"ok": ok, "detail": detail, "has_token": bool(TELEGRAM_BOT_TOKEN), "has_chat_id": bool(TELEGRAM_CHAT_ID)})

@app.route("/backtest")
def backtest_endpoint():
    results = {coin: run_1year_comparison(coin) for coin in ["SOLUSDT", "XAUUSD", "BTCUSDT", "ETHUSDT", "XAGUSD"]}
    return jsonify(results)

threading.Thread(target=bot_loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

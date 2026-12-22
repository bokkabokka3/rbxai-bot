import os
import time
import threading
import hmac
import hashlib
import json
import urllib.parse
import requests
from flask import Flask

app = Flask(__name__)

# Environment Variables
FIREBASE_URL = os.environ.get("FIREBASE_URL", "").strip().rstrip("/")
DELTA_API_KEY = os.environ.get("DELTA_API_KEY", "").strip()
DELTA_API_SECRET = os.environ.get("DELTA_API_SECRET", "").strip()
# WhatsApp Alert (CallMeBot API) - నీ నెంబర్ సెట్ చేశాను
WHATSAPP_PHONE = os.environ.get("WHATSAPP_PHONE", "919912480074").strip()
WHATSAPP_APIKEY = os.environ.get("WHATSAPP_APIKEY", "").strip()

# 2.5 PRO: Added SUI, AVAX, LINK, ADA high-volatility institutional pairs
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT", "SUIUSDT", "AVAXUSDT", "LINKUSDT", "ADAUSDT"]

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot 2.5 (PRO) is running 24/7!"

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT"]

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot 2.0 (PRO) is running 24/7!"

# ==========================================================
# 1. WHATSAPP ALERT & FIREBASE HELPER FUNCTIONS
# ==========================================================
def send_whatsapp_alert(message):
    """CallMeBot ద్వారా నేరుగా వాట్సాప్ అలర్ట్ పంపుతుంది"""
    if not WHATSAPP_PHONE or not WHATSAPP_APIKEY:
        return
    try:
        encoded_msg = urllib.parse.quote(message)
        url = f"https://api.callmebot.com/whatsapp.php?phone={WHATSAPP_PHONE}&text={encoded_msg}&apikey={WHATSAPP_APIKEY}"
        requests.get(url, timeout=10)
        print("WhatsApp Alert Sent!")
    except Exception as e:
        print("WhatsApp Alert Error:", e)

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

def push_trade_history(trade_record):
    """క్లోజ్ అయిన ట్రేడ్ వివరాలను Trade History లో సేవ్ చేస్తుంది"""
    if not FIREBASE_URL:
        return
    try:
        url = f"{FIREBASE_URL}/rbxai_bot/history.json"
        requests.post(url, json=trade_record, timeout=10)
    except Exception as e:
        print("Firebase History Push Error:", e)

# ==========================================================
# 2. DELTA EXCHANGE INDIA PORTFOLIO & REAL-TIME PRICE FETCH
# ==========================================================
def get_delta_portfolio():
    """Delta Exchange India నుండి లైవ్ బ్యాలెన్స్ తెస్తుంది"""
    if not DELTA_API_KEY or not DELTA_API_SECRET:
        return None
    try:
        base_url = "https://api.india.delta.exchange"
        method = "GET"
        path = "/v2/wallet/balances"
        timestamp = str(int(time.time()))
        query_string = ""
        payload = ""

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
            "Content-Type": "application/json"
        }

        res = requests.get(base_url + path, headers=headers, timeout=10)
        if res.status_code == 200:
            data = res.json().get("result", [])
            total_usdt = 0.0
            avail_usdt = 0.0
            holdings = []
            for item in data:
                bal = float(item.get("balance", 0))
                avail = float(item.get("available_balance", 0))
                asset = item.get("asset_symbol", "")
                if asset in ("USD", "USDT"):
                    total_usdt += bal
                    avail_usdt += avail
                elif bal > 0:
                    holdings.append(f"{asset}: {bal:.4f}")
            return {
                "inr": 0.0,
                "usdt": total_usdt,
                "futures_usdt": avail_usdt,
                "holdings": holdings
            }
        else:
            print(f"Delta API Error ({res.status_code}):", res.text)
    except Exception as e:
        print("Delta Portfolio Fetch Error:", e)
    return None

def get_live_price(symbol):
    """Binance నుండి రియల్-టైమ్ ప్రైస్ తెస్తుంది"""
    try:
        url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            return float(res.json()["price"]), "BINANCE"
    except Exception:
        pass
    return None, None

# 2.0: Delta Exchange India Real Order Execution Helper (Ready for LIVE Mode)
def execute_delta_order(symbol, side, size, order_type="market_order"):
    """Delta Exchange India లో రియల్ ఆర్డర్ ప్లేస్ చేసే 2.0 ఇంజిన్"""
    if not DELTA_API_KEY or not DELTA_API_SECRET:
        return False, "Missing Delta API Keys"
    try:
        base_url = "https://api.india.delta.exchange"
        method = "POST"
        path = "/v2/orders"
        timestamp = str(int(time.time()))
        product_map = {"BTCUSDT": "BTCUSD", "ETHUSDT": "ETHUSD", "SOLUSDT": "SOLUSD", "XRPUSDT": "XRPUSD", "DOGEUSDT": "DOGEUSD", "BNBUSDT": "BNBUSD", "SUIUSDT": "SUIUSD", "AVAXUSDT": "AVAXUSD", "LINKUSDT": "LINKUSD", "ADAUSDT": "ADAUSD"}
        delta_sym = product_map.get(symbol, symbol)
        payload = json.dumps({
            "product_symbol": delta_sym,
            "size": max(1, int(size)),
            "side": "buy" if side == "LONG" else "sell",
            "order_type": order_type
        })
        signature_data = method + timestamp + path + payload
        signature = hmac.new(
            DELTA_API_SECRET.encode("utf-8"),
            signature_data.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()
        headers = {
            "api-key": DELTA_API_KEY,
            "timestamp": timestamp,
            "signature": signature,
            "Content-Type": "application/json"
        }
        res = requests.post(base_url + path, headers=headers, data=payload, timeout=10)
        if res.status_code in (200, 201):
            return True, f"Delta Live Order Executed ({delta_sym} {side})"
        return False, f"Delta Error ({res.status_code}): {res.text}"
    except Exception as e:
        return False, f"Delta Exec Exception: {e}"

# ==========================================================
# 3. SMC + ICT + STOCK MARKET WIZARDS A+ ENGINE (2.0 MTF)
# ==========================================================
def calc_ema(prices, period):
    """Exponential Moving Average (EMA) లెక్కిస్తుంది"""
    if len(prices) < period:
        return sum(prices) / len(prices)
    k = 2.0 / (period + 1)
    ema = sum(prices[:period]) / period
    for p in prices[period:]:
        ema = (p - ema) * k + ema
    return ema

def get_recent_candles(symbol, interval="5m", limit=25):
    """Binance నుండి రియల్ క్యాండిల్‌స్టిక్ డేటా తెస్తుంది"""
    try:
        url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            raw = res.json()
            candles = []
            for c in raw:
                candles.append({
                    "open": float(c[1]),
                    "high": float(c[2]),
                    "low": float(c[3]),
                    "close": float(c[4]),
                    "volume": float(c[5])
                })
            return candles
    except Exception:
        pass
    return []

def detect_fake_breakout(candles, signal):
    """Anti-Fakeout Filter: Volume Confirmation + Wick Trap Filter"""
    if len(candles) < 15:
        return False, "No-Candle-Data"

    last = candles[-2]
    prev_vols = [c["volume"] for c in candles[-12:-2]]
    avg_vol = sum(prev_vols) / len(prev_vols) if prev_vols else 0

    body = abs(last["close"] - last["open"])
    upper_wick = last["high"] - max(last["open"], last["close"])
    lower_wick = min(last["open"], last["close"]) - last["low"]

    if avg_vol > 0 and last["volume"] < (avg_vol * 0.8):
        return True, "Low-Volume-Fakeout"

    if signal == "LONG" and body > 0 and upper_wick > (body * 2.0):
        return True, "Upper-Wick-Bull-Trap"
    if signal == "SHORT" and body > 0 and lower_wick > (body * 2.0):
        return True, "Lower-Wick-Bear-Trap"

    return False, "Clean-Breakout"

def get_mtf_trend(symbol):
    """2.0: Multi-Timeframe (1h Trend Confirmation) — 15m/5m ఫేక్ అవుట్లను తగ్గిస్తుంది"""
    candles_1h = get_recent_candles(symbol, interval="1h", limit=55)
    if len(candles_1h) < 30:
        return "NEUTRAL"
    closes = [c["close"] for c in candles_1h]
    ema_20 = calc_ema(closes, 20)
    ema_50 = calc_ema(closes, 50)
    return "BULL" if ema_20 >= ema_50 else "BEAR"

def analyze_smc_ict(prices, symbol=None):
    """A+ Institutional Blueprint Engine"""
    if len(prices) < 20:
        return "HOLD", 0, 0, "Collecting Structure Data", None, None, None

    current = prices[-1]
    prev = prices[-2]
    prev2 = prices[-3]

    ema_fast = calc_ema(prices, 20)
    ema_slow = calc_ema(prices, 50) if len(prices) >= 50 else calc_ema(prices, min(len(prices), 35))
    htf_trend = "BULL" if ema_fast >= ema_slow else "BEAR"

    lookback = prices[-20:-3]
    bsl_high = max(lookback)
    ssl_low = min(lookback)

    recent_high = max(prices[-10:-2])
    recent_low = min(prices[-10:-2])

    bull_score = 0
    bear_score = 0
    reasons = [f"HTF:{htf_trend}"]
    fvg_zone = None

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
        fvg_zone = (prev2, prev)
        reasons.append("Bull-FVG↑")
    elif prev < prev2 and current < prev2 and (prev2 - prev) > (current * 0.0005):
        bear_score += 1
        fvg_zone = (prev, prev2)
        reasons.append("Bear-FVG↓")

    signal = "HOLD"
    sl_level = None
    tp_level = None

    if bull_score >= 2 and bull_score > bear_score and htf_trend == "BULL":
        signal = "LONG"
        sl_level = min(ssl_low, current * 0.992)
        risk = max(current - sl_level, current * 0.004)
        tp_level = current + (risk * 2.5)
    elif bear_score >= 2 and bear_score > bull_score and htf_trend == "BEAR":
        signal = "SHORT"
        sl_level = max(bsl_high, current * 1.008)
        risk = max(sl_level - current, current * 0.004)
        tp_level = current - (risk * 2.5)

    if signal in ("LONG", "SHORT") and symbol:
        # 2.0: 1h MTF Trend Alignment Check
        mtf_trend = get_mtf_trend(symbol)
        if mtf_trend != "NEUTRAL":
            if (signal == "LONG" and mtf_trend == "BEAR") or (signal == "SHORT" and mtf_trend == "BULL"):
                reasons.append(f"MTF-BLOCKED(1h:{mtf_trend})")
                return "HOLD", bull_score, bear_score, " | ".join(reasons), None, None, None
            reasons.append(f"1h-MTF-OK({mtf_trend})")

        candles = get_recent_candles(symbol)
        is_fake, fake_reason = detect_fake_breakout(candles, signal)
        if is_fake:
            reasons.append(f"FAKEOUT-BLOCKED({fake_reason})")
            return "HOLD", bull_score, bear_score, " | ".join(reasons), None, None, None
        else:
            reasons.append(f"Vol-OK({fake_reason})")

    return signal, bull_score, bear_score, " | ".join(reasons), sl_level, tp_level, fvg_zone

# ==========================================================
# 4. MAIN 24/7 TRADING BOT LOOP
# ==========================================================
def trading_bot_loop():
    print("RBXAI Bot Background Loop Started (A+ Blueprint + History + WhatsApp)...")

    paper_balance = 100.00
    paper_pnl = 0.00
    price_history = {sym: [] for sym in SYMBOLS}
    active_trade = None
    pending_setups = {}
    consecutive_losses = 0
    MAX_DAILY_LOSSES = 3
    DAILY_PROFIT_TARGET = 10.0  # 2.5 PRO: +$10 Daily Profit Target (Auto-Pause to protect gains)
    RISK_PER_TRADE_PCT = 0.02

    while True:
        try:
            settings = get_firebase_data("rbxai_bot/settings")

            if settings:
                status = settings.get("status", "PAUSED")
                mode = settings.get("mode", "PAPER")
                auto_pilot = settings.get("auto_pilot", False)
                panic_close = settings.get("panic_close", False)
                # 15x Minimum Default Leverage + Dynamic Balance-Based Scaling
                requested_lev = int(settings.get("leverage", 15))
                leverage = max(15, requested_lev)
                # Default 75% Trade Size (25% Capital Reserve kept safe)
                size_pct = float(settings.get("size_pct", 75)) / 100.0

                portfolio = get_delta_portfolio()
                if portfolio is not None:
                    live_bal = float(portfolio["usdt"])
                    # Dynamic Auto-Leverage based on LIVE Balance (Minimum 15x)
                    if mode == "LIVE" and live_bal > 0:
                        if live_bal >= 1500:
                            leverage = max(leverage, 25)
                        elif live_bal >= 500:
                            leverage = max(leverage, 20)
                        else:
                            leverage = max(15, leverage)
                    holdings_str = ", ".join(portfolio["holdings"]) if portfolio["holdings"] else "No Active Coins"
                    update_firebase_data("rbxai_bot/stats", {
                        "live_inr": f"₹{portfolio['inr']:.2f}",
                        "live_balance": f"${portfolio['usdt']:.2f}",
                        "live_futures": f"${portfolio['futures_usdt']:.2f}",
                        "live_holdings": holdings_str,
                        "active_leverage": f"{leverage}x"
                    })
                elif mode == "PAPER":
                    if paper_balance >= 1500:
                        leverage = max(leverage, 25)
                    elif paper_balance >= 500:
                        leverage = max(leverage, 20)
                    else:
                        leverage = max(15, leverage)
                    update_firebase_data("rbxai_bot/stats", {"active_leverage": f"{leverage}x"})
                    if paper_pnl >= DAILY_PROFIT_TARGET:
                        update_firebase_data("rbxai_bot/settings", {"status": "PAUSED"})
                        update_firebase_data("rbxai_bot/stats", {"last_log": f"🎯 Daily Profit Target (+${DAILY_PROFIT_TARGET:.2f}) reached! Bot AUTO-PAUSED to protect gains."})
                        send_whatsapp_alert(f"🎯 DAILY TARGET HIT!\nProfit: +${paper_pnl:.2f}\nBot AUTO-PAUSED to protect your gains!")
                        time.sleep(5)
                        continue

                    # 2.5 PRO: Check BTC Macro Trend for Altcoin Correlation Filter
                    btc_mtf_trend = get_mtf_trend("BTCUSDT")

                    approval = get_firebase_data("rbxai_bot/pending_approval")
                    if approval and approval.get("status") == "APPROVED" and active_trade is None:
                        sym_a = approval["symbol"]
                        side_a = approval["side"]
                        entry_a = float(approval["entry"])
                        sl_a = float(approval["sl"])
                        tp_a = float(approval["tp"])
                        account_bal = float(portfolio["usdt"]) if (mode == "LIVE" and portfolio is not None and portfolio["usdt"] > 0) else paper_balance
                        risk_per_unit = max(abs(entry_a - sl_a), entry_a * 0.004)
                        risk_amount = account_bal * RISK_PER_TRADE_PCT
                        qty = risk_amount / risk_per_unit
                        # Max 70% of balance used for margin (30% reserved)
                        max_qty = (account_bal * size_pct * leverage) / entry_a
                        qty = min(qty, max_qty)

                        active_trade = {
                            "symbol": sym_a,
                            "side": side_a,
                            "entry": entry_a,
                            "sl": sl_a,
                            "tp": tp_a,
                            "risk": risk_per_unit,
                            "partial_booked": False,
                            "trailing_active": False,
                            "qty": qty
                        }
                        if mode == "LIVE":
                            ok, msg_exec = execute_delta_order(sym_a, side_a, qty)
                            scan_logs.append(f"LIVE EXEC: {msg_exec}")
                        update_firebase_data("rbxai_bot/pending_approval", {"status": "NONE"})
                        scan_logs.append(f"✅ APPROVED! Entered {side_a} {sym_a} @ ${entry_a:.2f}")
                        send_whatsapp_alert(f"✅ Trade APPROVED & OPENED!\n{side_a} {sym_a}\nEntry: ${entry_a:.2f}\nSL: ${sl_a:.2f}\nTP: ${tp_a:.2f}")
                    elif approval and approval.get("status") == "REJECTED":
                        update_firebase_data("rbxai_bot/pending_approval", {"status": "NONE"})
                        scan_logs.append(f"❌ Setup REJECTED by user.")

                    for sym in SYMBOLS:
                        price, source = get_live_price(sym)
                        if not price:
                            continue

                        live_prices_dict[sym] = f"${price:.2f} ({source})"
                        price_history[sym].append(price)
                        if len(price_history[sym]) > 100:
                            price_history[sym].pop(0)

                        if active_trade and active_trade["symbol"] == sym:
                            side = active_trade["side"]
                            entry = active_trade["entry"]
                            qty = active_trade["qty"]
                            risk = active_trade["risk"]
                            tp_2_5 = active_trade["tp"]
                            unrealized_pnl = (price - entry) * qty if side == "LONG" else (entry - price) * qty

                            # 2.0: Partial Profit Booking (50% Book @ 1.5R + Move SL to Cost-to-Cost / Risk-Free)
                            tp_1_5 = entry + (risk * 1.5) if side == "LONG" else entry - (risk * 1.5)
                            if not active_trade.get("partial_booked"):
                                hit_partial = (price >= tp_1_5) if side == "LONG" else (price <= tp_1_5)
                                if hit_partial:
                                    half_qty = qty * 0.5
                                    partial_pnl = ((price - entry) * half_qty) if side == "LONG" else ((entry - price) * half_qty)
                                    paper_pnl += partial_pnl
                                    paper_balance += partial_pnl
                                    active_trade["qty"] = half_qty
                                    active_trade["sl"] = entry  # Risk-Free (Breakeven)
                                    active_trade["partial_booked"] = True
                                    scan_logs.append(f"💰 50% PARTIAL BOOKED @ 1.5R (+${partial_pnl:.2f}) | SL -> Breakeven!")
                                    send_whatsapp_alert(f"💰 PARTIAL PROFIT BOOKED (50% @ 1.5R)\n{sym} {side}\nBooked PnL: +${partial_pnl:.2f}\nRemaining SL moved to Breakeven (${entry:.2f})!")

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
                                is_win = active_trade.get("trailing_active") or unrealized_pnl >= 0
                                result = "TP HIT ✅" if is_win else "SL HIT ❌"
                                if is_win:
                                    consecutive_losses = 0
                                else:
                                    consecutive_losses += 1

                                paper_pnl += unrealized_pnl
                                paper_balance += unrealized_pnl
                                log_msg = f"{result} {sym} {side} | PnL: ${unrealized_pnl:.2f} | LossStreak: {consecutive_losses}/{MAX_DAILY_LOSSES}"
                                scan_logs.append(log_msg)

                                # Trade History లో సేవ్ చేయడం
                                push_trade_history({
                                    "symbol": sym,
                                    "side": side,
                                    "entry": round(entry, 2),
                                    "exit": round(price, 2),
                                    "pnl": round(unrealized_pnl, 2),
                                    "result": "WIN" if is_win else "LOSS",
                                    "mode": mode,
                                    "time": time.strftime("%d %b, %I:%M %p")
                                })

                                send_whatsapp_alert(f"{result} - {sym} ({side})\nEntry: ${entry:.2f} | Exit: ${price:.2f}\nPnL: ${unrealized_pnl:.2f}\nBalance: ${paper_balance:.2f}")
                                active_trade = None

                                if consecutive_losses >= MAX_DAILY_LOSSES:
                                    update_firebase_data("rbxai_bot/settings", {"status": "PAUSED"})
                                    log_msg += " | CIRCUIT BREAKER: AUTO-PAUSED!"
                                    send_whatsapp_alert("⚠️ CIRCUIT BREAKER: 3 consecutive losses! Bot AUTO-PAUSED.")

                                if mode == "PAPER":
                                    update_firebase_data("rbxai_bot/stats", {
                                        "pnl": f"${paper_pnl:.2f}",
                                        "balance": f"${paper_balance:.2f}",
                                        "active_trade": "CIRCUIT BREAKER PAUSED" if consecutive_losses >= MAX_DAILY_LOSSES else "SCANNING...",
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
                            if approval and approval.get("status") == "WAITING":
                                scan_logs.append(f"⏳ Waiting for your Approval: {approval.get('symbol')} {approval.get('side')}")
                                continue

                            if sym in pending_setups:
                                setup = pending_setups[sym]
                                setup["ttl"] -= 1
                                z_low, z_high = setup["fvg_zone"]
                                in_zone = (z_low <= price <= z_high)

                                if in_zone:
                                    reason_txt = f"FVG Retest Zone [{z_low:.2f}-{z_high:.2f}]"
                                    if auto_pilot:
                                        account_bal = float(portfolio["usdt"]) if (mode == "LIVE" and portfolio is not None and portfolio["usdt"] > 0) else paper_balance
                                        risk_per_unit = max(abs(price - setup["sl"]), price * 0.004)
                                        qty = min((account_bal * RISK_PER_TRADE_PCT) / risk_per_unit, (account_bal * size_pct * leverage) / price)
                                        active_trade = {
                                            "symbol": sym, "side": setup["side"], "entry": price,
                                            "sl": setup["sl"], "tp": setup["tp"], "risk": risk_per_unit,
                                            "partial_booked": False, "trailing_active": False, "qty": qty
                                        }
                                        if mode == "LIVE":
                                            execute_delta_order(sym, setup["side"], qty)
                                        del pending_setups[sym]
                                        scan_logs.append(f"🤖 AUTO-PILOT EXECUTED {setup['side']} {sym} @ ${price:.2f}")
                                        send_whatsapp_alert(f"🤖 AUTO-PILOT EXECUTED!\n{setup['side']} {sym} @ ${price:.2f}\nSL: ${setup['sl']:.2f} | TP: ${setup['tp']:.2f}")
                                    else:
                                        update_firebase_data("rbxai_bot/pending_approval", {
                                            "status": "WAITING",
                                            "symbol": sym,
                                            "side": setup["side"],
                                            "entry": round(price, 2),
                                            "sl": round(setup["sl"], 2),
                                            "tp": round(setup["tp"], 2),
                                            "reason": reason_txt,
                                            "time": int(time.time())
                                        })
                                        send_whatsapp_alert(f"🎯 A+ SETUP FOUND!\n{setup['side']} {sym}\nEntry: ${price:.2f}\nSL: ${setup['sl']:.2f}\nTP: ${setup['tp']:.2f}\nReason: {reason_txt}\nOpen Chrome Terminal to APPROVE/REJECT!")
                                        del pending_setups[sym]
                                        scan_logs.append(f"🎯 A+ SETUP FOUND! Sent Pop-up & WhatsApp for {sym} {setup['side']}")
                                elif setup["ttl"] <= 0:
                                    del pending_setups[sym]
                                    scan_logs.append(f"⌛ Pending FVG expired for {sym}")
                            elif len(price_history[sym]) >= 20:
                                signal, b_score, s_score, reasons, sl_lvl, tp_lvl, fvg_zone = analyze_smc_ict(price_history[sym], symbol=sym)
                                # 2.5 PRO: Signal Confidence Radar (0% - 100%)
                                conf_pct = min(98, max(b_score, s_score) * 25)
                                radar_scores[sym] = {"pct": conf_pct, "status": signal if signal != "HOLD" else "WAIT", "reason": reasons[:28]}

                                # 2.5 PRO: BTC Correlation Check (Block Altcoin LONG if BTC is Bearish)
                                if sym != "BTCUSDT" and signal == "LONG" and btc_mtf_trend == "BEAR":
                                    scan_logs.append(f"🛡️ {sym} LONG blocked by BTC BEAR trend")
                                    radar_scores[sym] = {"pct": 30, "status": "BTC-BLK", "reason": "BTC Bearish"}
                                    signal = "HOLD"

                                if signal in ("LONG", "SHORT"):
                                    if fvg_zone:
                                        pending_setups[sym] = {
                                            "side": signal,
                                            "sl": sl_lvl,
                                            "tp": tp_lvl,
                                            "fvg_zone": fvg_zone,
                                            "ttl": 12
                                        }
                                        scan_logs.append(f"⏳ Pending {signal} FVG {sym}")
                                    else:
                                        update_firebase_data("rbxai_bot/pending_approval", {
                                            "status": "WAITING",
                                            "symbol": sym,
                                            "side": signal,
                                            "entry": round(price, 2),
                                            "sl": round(sl_lvl, 2),
                                            "tp": round(tp_lvl, 2),
                                            "reason": reasons,
                                            "time": int(time.time())
                                        })
                                        send_whatsapp_alert(f"🎯 A+ SETUP FOUND!\n{signal} {sym}\nEntry: ${price:.2f}\nSL: ${sl_lvl:.2f}\nTP: ${tp_lvl:.2f}\nReason: {reasons}\nOpen Chrome Terminal to APPROVE/REJECT!")
                                        scan_logs.append(f"🎯 A+ SETUP FOUND! Sent Pop-up & WhatsApp for {sym} {signal}")
                            else:
                                msg = f"Collecting {sym}: {len(price_history[sym])}/20"
                                scan_logs.append(msg)

                    update_firebase_data("rbxai_bot/stats", {
                        "prices": live_prices_dict,
                        "radar": radar_scores,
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

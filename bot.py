import time
import json
import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone
import requests

# ==================== CONFIGURATION ====================
BASE_URL = "https://data-api.binance.vision/api/v3/klines"
SYMBOLS = ["ETHUSDT", "SOLUSDT", "SUIUSDT", "XRPUSDT"]
STATE_FILE = "bot_v93_state.json"

START_EQUITY = 1000.0
LEVERAGE = 5
MAX_MARGIN_PCT = 0.40
MAX_OPEN_TRADES = 2          # Safety: Max concurrent open positions
RISK_PER_TRADE_PCT = 0.005   # 0.5% risk per trade
FEE_RATE_PER_SIDE = 0.0005   # 0.05% taker fee per side
COOLDOWN_SEC = 1800          # 30 mins cooldown after trade close
POLL_INTERVAL_SEC = 60       # Check market every 60 seconds

# Indicator & Strategy Parameters (Winning v9.3 Config)
HTF_EMA_PERIOD = 200
HTF_ST_PERIOD, HTF_ST_MULT = 10, 3.0
LTF_ST_PERIOD, LTF_ST_MULT = 10, 2.0
MIN_ADX_1H = 18.0
RR_RATIO = 5.0               # 0.5% risk * 5 = 2.5% target
BE_TRIGGER_R = 2.0           # Move SL to Entry at +2R

SESSION = requests.Session()
RADAR_DATA = {}
LIVE_PRICES = {}
LAST_SCAN_MS = 0


# ==================== RENDER PORT HANDLER ====================
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            state = load_state()
            # Calculate live unrealized PnL for open positions
            open_pos = {}
            total_unrealized = 0.0
            for sym, pos in state.get("positions", {}).items():
                cur_p = LIVE_PRICES.get(sym, pos["entry"])
                move = (cur_p - pos["entry"]) / pos["entry"] if pos["side"] == "LONG" else (pos["entry"] - cur_p) / pos["entry"]
                upnl = (pos["margin"] * LEVERAGE * move) - pos["fee"]
                total_unrealized += upnl
                open_pos[sym] = {
                    **pos,
                    "live_price": round(cur_p, 4),
                    "unrealized_pnl": round(upnl, 2),
                    "move_pct": round(move * 100.0, 2),
                }
            payload = {
                "version": "9.3",
                "scan_ms": LAST_SCAN_MS,
                "equity": round(state["equity"], 2),
                "unrealized_pnl": round(total_unrealized, 2),
                "open_positions": open_pos,
                "stats": state["stats"],
                "history": state.get("history", []),
                "radar": RADAR_DATA,
            }
            self.wfile.write(json.dumps(payload).encode("utf-8"))
        elif self.path == "/reset":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            state = load_state()
            state["equity"] = START_EQUITY
            state["peak_equity"] = START_EQUITY
            state["positions"] = {}
            state["cooldowns"] = {}
            state["stats"] = {"wins": 0, "losses": 0, "pnl": 0.0}
            # Preserve trade history permanently on reset
            save_state(state)
            self.wfile.write(json.dumps({"ok": True, "equity": START_EQUITY}).encode("utf-8"))
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"RBXAI v9.3 Live - Radar Active")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    print(f"[PORT] Health server listening on port {port}", flush=True)
    server.serve_forever()


# ==================== STATE MANAGEMENT ====================
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                data = json.load(f)
                data.setdefault("history", [])
                return data
        except Exception:
            pass
    return {
        "equity": START_EQUITY,
        "peak_equity": START_EQUITY,
        "positions": {},
        "cooldowns": {},
        "last_candle_ts": {},
        "stats": {"wins": 0, "losses": 0, "pnl": 0.0},
        "history": [],
    }


def save_state(state):
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"[WARN] Failed to save state: {e}", flush=True)


# ==================== MARKET DATA ====================
def fetch_klines(symbol, interval, limit=250):
    try:
        r = SESSION.get(
            BASE_URL,
            params={"symbol": symbol, "interval": interval, "limit": limit},
            timeout=15,
        )
        if r.status_code == 200:
            return r.json()
    except Exception as e:
        print(f"[ERR] Fetch {symbol} {interval}: {e}", flush=True)
    return []


# ==================== INDICATORS ====================
def calc_ema(vals, period):
    if not vals:
        return []
    k = 2.0 / (period + 1)
    e = vals[0]
    out = [e]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
        out.append(e)
    return out


def calc_macd_hist(vals):
    e12, e26 = calc_ema(vals, 12), calc_ema(vals, 26)
    macd = [e12[i] - e26[i] for i in range(len(vals))]
    sig = calc_ema(macd, 9)
    return [macd[i] - sig[i] for i in range(len(vals))]


def calc_atr(h, l, c, period=14):
    atr = [0.0] * len(c)
    if len(c) < period + 1:
        return atr
    trs = [h[0] - l[0]] + [
        max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        for i in range(1, len(c))
    ]
    cur = sum(trs[:period]) / period
    atr[period - 1] = cur
    for i in range(period, len(c)):
        cur = (cur * (period - 1) + trs[i]) / period
        atr[i] = cur
    return atr


def calc_adx(h, l, c, period=14):
    n = len(c)
    adx = [0.0] * n
    if n < period * 2 + 2:
        return adx
    pdm, mdm, tr = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        mdm[i] = dn if (dn > up and dn > 0) else 0.0
        tr[i] = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
    atr_s = sum(tr[1 : period + 1])
    p_s = sum(pdm[1 : period + 1])
    m_s = sum(mdm[1 : period + 1])
    dx_list = []
    for i in range(period + 1, n):
        atr_s = atr_s - atr_s / period + tr[i]
        p_s = p_s - p_s / period + pdm[i]
        m_s = m_s - m_s / period + mdm[i]
        p_di = 100 * p_s / atr_s if atr_s else 0
        m_di = 100 * m_s / atr_s if atr_s else 0
        dx = 100 * abs(p_di - m_di) / (p_di + m_di) if (p_di + m_di) else 0
        dx_list.append(dx)
        if len(dx_list) == period:
            adx[i] = sum(dx_list) / period
        elif len(dx_list) > period:
            adx[i] = (adx[i - 1] * (period - 1) + dx) / period
    return adx


def calc_supertrend(h, l, c, period=10, mult=3.0):
    atr = calc_atr(h, l, c, period)
    n = len(c)
    st_dir, upper, lower = [1] * n, [0.0] * n, [0.0] * n
    for i in range(period, n):
        hl2 = (h[i] + l[i]) / 2.0
        bu, bl = hl2 + mult * atr[i], hl2 - mult * atr[i]
        upper[i] = bu if (i == period or bu < upper[i - 1] or c[i - 1] > upper[i - 1]) else upper[i - 1]
        lower[i] = bl if (i == period or bl > lower[i - 1] or c[i - 1] < lower[i - 1]) else lower[i - 1]
        if i == period:
            st_dir[i] = 1
        elif st_dir[i - 1] == 1:
            st_dir[i] = -1 if c[i] < lower[i] else 1
        else:
            st_dir[i] = 1 if c[i] > upper[i] else -1
    return st_dir


# ==================== CORE ENGINE LOGIC ====================
def now_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def check_symbol(sym, state):
    now_ts = int(time.time())
    k5 = fetch_klines(sym, "5m", 100)
    if len(k5) < 40:
        return

    p = float(k5[-1][4])
    LIVE_PRICES[sym] = p
    pos = state["positions"].get(sym)

    # 1. Manage Open Position
    if pos:
        rd = pos["r_dist"]
        if not pos["be"] and rd > 0:
            if (pos["side"] == "LONG" and p >= pos["entry"] + rd * BE_TRIGGER_R) or (
                pos["side"] == "SHORT" and p <= pos["entry"] - rd * BE_TRIGGER_R
            ):
                pos["sl"] = pos["entry"]
                pos["be"] = True
                print(f"[{now_str()}] [BE] {sym} {pos['side']} SL moved to Break-Even @ {pos['entry']:.4f}", flush=True)
                save_state(state)

        hit_tp = (pos["side"] == "LONG" and p >= pos["tp"]) or (pos["side"] == "SHORT" and p <= pos["tp"])
        hit_sl = (pos["side"] == "LONG" and p <= pos["sl"]) or (pos["side"] == "SHORT" and p >= pos["sl"])
        if hit_tp or hit_sl:
            move = (p - pos["entry"]) / pos["entry"] if pos["side"] == "LONG" else (pos["entry"] - p) / pos["entry"]
            pnl = (pos["margin"] * LEVERAGE * move) - pos["fee"]
            state["equity"] += pnl
            state["peak_equity"] = max(state["peak_equity"], state["equity"])
            state["stats"]["pnl"] += pnl
            if pnl >= 0:
                state["stats"]["wins"] += 1
            else:
                state["stats"]["losses"] += 1
            reason = "TP" if hit_tp else ("BE" if pos["be"] else "SL")
            print(
                f"[{now_str()}] [CLOSE-{reason}] {sym} {pos['side']} Exit:{p:.4f} PnL:${pnl:+.2f} | Eq:${state['equity']:.2f}",
                flush=True,
            )
            state.setdefault("history", []).append({
                "symbol": sym,
                "side": pos["side"],
                "entry": round(pos["entry"], 4),
                "exit": round(p, 4),
                "reason": reason,
                "pnl": round(pnl, 2),
                "closed_at": now_str(),
            })
            del state["positions"][sym]
            state["cooldowns"][sym] = now_ts + COOLDOWN_SEC
            save_state(state)
        return

    # 2. Check Entry Filters
    if len(state["positions"]) >= MAX_OPEN_TRADES:
        return
    if now_ts < state["cooldowns"].get(sym, 0):
        return
    candle_ts = int(k5[-2][0])
    if state["last_candle_ts"].get(sym) == candle_ts:
        return

    k4h = fetch_klines(sym, "4h", 250)
    k1h = fetch_klines(sym, "1h", 100)
    k15 = fetch_klines(sym, "15m", 60)
    if len(k4h) < 210 or len(k1h) < 60 or len(k15) < 40:
        return

    # 4H Trend Bias (EMA 200 + SuperTrend)
    h4 = [float(x[2]) for x in k4h]
    l4 = [float(x[3]) for x in k4h]
    c4 = [float(x[4]) for x in k4h]
    ema4h = calc_ema(c4, HTF_EMA_PERIOD)
    st4h = calc_supertrend(h4, l4, c4, HTF_ST_PERIOD, HTF_ST_MULT)
    if c4[-2] > ema4h[-2] and st4h[-2] == 1:
        bias = "BULL"
    elif c4[-2] < ema4h[-2] and st4h[-2] == -1:
        bias = "BEAR"
    else:
        bias = "NEUTRAL"

    # 1H ADX Momentum Filter
    h1 = [float(x[2]) for x in k1h]
    l1 = [float(x[3]) for x in k1h]
    c1 = [float(x[4]) for x in k1h]
    adx_val = calc_adx(h1, l1, c1, 14)[-2]
    adx_ok = adx_val >= MIN_ADX_1H

    # 15m SMC (Liquidity Sweep OR FVG)
    o15 = [float(x[1]) for x in k15]
    h15 = [float(x[2]) for x in k15]
    l15 = [float(x[3]) for x in k15]
    c15 = [float(x[4]) for x in k15]
    prev_high = max(h15[-29:-5])
    prev_low = min(l15[-29:-5])
    hh1, hh2, hh3 = h15[-4], h15[-3], h15[-2]
    ll1, ll2, ll3 = l15[-4], l15[-3], l15[-2]
    cc3, oo3 = c15[-2], o15[-2]

    bull_poi = (min(ll1, ll2, ll3) < prev_low and cc3 > prev_low and cc3 > oo3) or (ll3 > hh1)
    bear_poi = (max(hh1, hh2, hh3) > prev_high and cc3 < prev_high and cc3 < oo3) or (hh3 < ll1)
    smc_ok = (bias == "BULL" and bull_poi) or (bias == "BEAR" and bear_poi)

    # 5m SuperTrend + Strong Close + MACD Histogram Momentum
    o5 = [float(x[1]) for x in k5]
    h5 = [float(x[2]) for x in k5]
    l5 = [float(x[3]) for x in k5]
    c5 = [float(x[4]) for x in k5]
    st5 = calc_supertrend(h5, l5, c5, LTF_ST_PERIOD, LTF_ST_MULT)
    mh5 = calc_macd_hist(c5)

    st5_bull = (st5[-2] == 1) and (c5[-2] > o5[-2] and c5[-2] > h5[-3]) and (mh5[-2] > mh5[-3])
    st5_bear = (st5[-2] == -1) and (c5[-2] < o5[-2] and c5[-2] < l5[-3]) and (mh5[-2] < mh5[-3])
    ltf_ok = (bias == "BULL" and st5_bull) or (bias == "BEAR" and st5_bear)

    # Update live v9.3 Radar (4/4 Exact Match Required)
    checks = [bias != "NEUTRAL", adx_ok, smc_ok, ltf_ok]
    matched = sum(1 for c in checks if c)
    RADAR_DATA[sym] = {
        "price": round(p, 4),
        "bias": bias,
        "adx": round(adx_val, 1),
        "checks": {"4h": bias != "NEUTRAL", "1h_adx": adx_ok, "15m_smc": smc_ok, "5m_st_macd": ltf_ok},
        "matched": f"{matched}/4",
        "ready": matched == 4,
    }
    print(
        f"[RADAR] {sym:<8} ${p:<8.4f} | 4H:{bias:<7} | ADX:{adx_val:>4.1f}({'OK' if adx_ok else 'NO'}) "
        f"| SMC:{'OK' if smc_ok else 'NO'} | 5m:{'OK' if ltf_ok else 'NO'} | MATCH:{matched}/4",
        flush=True,
    )

    if matched < 4:
        return

    sig, sl_price = None, 0.0
    if bias == "BULL" and bull_poi and st5_bull:
        sig, sl_price = "LONG", min(ll1, ll2, ll3) * 0.999
    elif bias == "BEAR" and bear_poi and st5_bear:
        sig, sl_price = "SHORT", max(hh1, hh2, hh3) * 1.001

    if sig:
        rd = abs(p - sl_price)
        if p * 0.002 < rd < p * 0.030:
            state["last_candle_ts"][sym] = candle_ts
            eq = state["equity"]
            notional = min((eq * RISK_PER_TRADE_PCT) / (rd / p), eq * MAX_MARGIN_PCT * LEVERAGE)
            margin = notional / LEVERAGE
            fee = notional * FEE_RATE_PER_SIDE * 2
            tp_price = p + rd * RR_RATIO if sig == "LONG" else p - rd * RR_RATIO
            state["positions"][sym] = {
                "side": sig,
                "entry": p,
                "sl": sl_price,
                "tp": tp_price,
                "r_dist": rd,
                "be": False,
                "margin": margin,
                "fee": fee,
                "opened_at": now_str(),
            }
            save_state(state)
            print(
                f"[{now_str()}] [OPEN-{sig}] {sym} Entry:{p:.4f} SL:{sl_price:.4f} TP:{tp_price:.4f} Margin:${margin:.2f}",
                flush=True,
            )


def main():
    global LAST_SCAN_MS
    # Start lightweight HTTP server so Render detects open port cleanly
    threading.Thread(target=start_health_server, daemon=True).start()

    state = load_state()
    print("=" * 64, flush=True)
    print(f"RBXAI v9.3 PAPER BOT STARTED | Equity: ${state['equity']:.2f}", flush=True)
    print(f"Pairs: {SYMBOLS} | Risk: 0.5% | Target: 2.5% (5R) | MaxOpen: {MAX_OPEN_TRADES}", flush=True)
    print("=" * 64, flush=True)
    while True:
        try:
            t0 = time.time()
            for s in SYMBOLS:
                check_symbol(s, state)
            LAST_SCAN_MS = int((time.time() - t0) * 1000)
        except Exception as e:
            print(f"[LOOP ERR] {e}", flush=True)
        time.sleep(POLL_INTERVAL_SEC)


if __name__ == "__main__":
    main()

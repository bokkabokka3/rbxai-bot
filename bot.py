import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
import numpy as np

# ===================== CONFIG =====================
COIN = "XRPUSDT"
INTERVAL = "15m"
RISK_PCT = 0.010       # 1.0% risk per trade
MIN_SL_PCT = 0.010     # 1.0% SL width
RR_PARTIAL = 1.5       # 50% booking at 1.5R + SL -> Breakeven
RR_FINAL = 2.5         # Remaining 50% at 2.5R
FEE_BPS = 2.0
SLIP_BPS = 1.0
START_BALANCE = 1000.0
POLL_SECONDS = 20

# Firebase Realtime Database URL
FIREBASE_URL = os.environ.get(
    "FIREBASE_URL",
    "https://rajcryptoaialgo-default-rtdb.firebaseio.com"
).rstrip("/")

STATE_FILE = "rbx_xrp_state.json"


# ===================== FIREBASE HELPERS =====================
def fb_put(path, data):
    try:
        url = f"{FIREBASE_URL}/{path}.json"
        body = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="PUT",
            headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=15):
            pass
    except Exception as e:
        print(f"[FB PUT ERR] {path}: {e}")


def fb_get(path):
    try:
        url = f"{FIREBASE_URL}/{path}.json"
        with urllib.request.urlopen(url, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print(f"[FB GET ERR] {path}: {e}")
        return None


# ===================== BINANCE MARKET DATA =====================
def fetch_klines(symbol, interval, limit=400):
    qs = urllib.parse.urlencode({"symbol": symbol, "interval": interval, "limit": limit})
    url = f"https://api.binance.com/api/v3/klines?{qs}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for _ in range(5):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                rows = json.loads(resp.read().decode("utf-8"))
            times = np.array([int(r[0]) // 1000 for r in rows], dtype=np.int64)
            arr = np.array([[float(r[1]), float(r[2]), float(r[3]), float(r[4])] for r in rows], dtype=np.float64)
            return times, arr
        except Exception:
            time.sleep(2)
    raise RuntimeError("Failed to fetch Binance klines")


def ema(arr, p):
    out = np.full_like(arr, np.nan)
    if len(arr) < p:
        return out
    a = 2.0 / (p + 1.0)
    out[p - 1] = np.mean(arr[:p])
    for i in range(p, len(arr)):
        out[i] = a * arr[i] + (1.0 - a) * out[i - 1]
    return out


def build_1h_ema200(times, c):
    n = len(times)
    b = times // 3600
    starts = np.where(np.r_[True, b[1:] != b[:-1]])[0]
    c1 = np.array([c[(starts[k + 1] if k + 1 < len(starts) else n) - 1] for k in range(len(starts))])
    e200 = ema(c1, min(200, max(30, len(c1) // 2)))
    out = np.zeros(n, dtype=np.int8)
    for k in range(1, len(starts)):
        s, e = starts[k], (starts[k + 1] if k + 1 < len(starts) else n)
        if not np.isnan(e200[k - 1]):
            out[s:e] = 1 if c1[k - 1] > e200[k - 1] else -1
    return out


# ===================== BACKTEST ENGINE =====================
def run_backtest(times, arr, bias_1h, days=365):
    o, h, l, c = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
    n = len(c)
    cutoff_ts = times[-1] - days * 86400
    start_idx = max(30, int(np.searchsorted(times, cutoff_ts)))
    fee = (FEE_BPS + SLIP_BPS) / 10000.0
    eq, curve, pnls, wins = START_BALANCE, [START_BALANCE], [], 0

    i = start_idx
    while i < n - 30:
        b = bias_1h[i]
        if b == 0:
            i += 1
            continue

        rng_hi = np.max(h[i - 16:i - 4])
        rng_lo = np.min(l[i - 16:i - 4])
        ob_hi, ob_lo = max(o[i - 2], c[i - 2]), min(o[i - 2], c[i - 2])

        side = None
        if b == 1 and c[i - 1] > rng_hi and l[i] <= ob_hi and h[i] >= ob_lo:
            side = "LONG"
            entry = (0.5 * (ob_hi + ob_lo)) * (1.0 + fee)
            stop = min(min(l[i - 3:i + 1]) * 0.996, entry * (1.0 - MIN_SL_PCT))
        elif b == -1 and c[i - 1] < rng_lo and h[i] >= ob_lo and l[i] <= ob_hi:
            side = "SHORT"
            entry = (0.5 * (ob_hi + ob_lo)) * (1.0 - fee)
            stop = max(max(h[i - 3:i + 1]) * 1.004, entry * (1.0 + MIN_SL_PCT))

        if side is None:
            i += 1
            continue

        risk = abs(entry - stop)
        if risk <= 0:
            i += 1
            continue

        qty = (eq * RISK_PCT) / risk
        half_qty = qty * 0.5
        tp1 = entry + RR_PARTIAL * risk if side == "LONG" else entry - RR_PARTIAL * risk
        tp2 = entry + RR_FINAL * risk if side == "LONG" else entry - RR_FINAL * risk

        cur_stop = stop
        partial_done = False
        realized = 0.0
        exit_idx = min(i + 1 + 96, n - 1)
        closed_qty = 0.0

        for j in range(i + 1, exit_idx + 1):
            if side == "LONG":
                if not partial_done and h[j] >= tp1:
                    fill1 = tp1 * (1.0 - fee)
                    realized += (fill1 - entry) * half_qty - (entry + fill1) * half_qty * fee
                    closed_qty += half_qty
                    cur_stop = entry
                    partial_done = True
                if l[j] <= cur_stop:
                    rem = qty - closed_qty
                    fill2 = cur_stop * (1.0 - fee)
                    realized += (fill2 - entry) * rem - (entry + fill2) * rem * fee
                    closed_qty = qty
                    exit_idx = j
                    break
                if h[j] >= tp2:
                    rem = qty - closed_qty
                    fill2 = tp2 * (1.0 - fee)
                    realized += (fill2 - entry) * rem - (entry + fill2) * rem * fee
                    closed_qty = qty
                    exit_idx = j
                    break
            else:
                if not partial_done and l[j] <= tp1:
                    fill1 = tp1 * (1.0 + fee)
                    realized += (entry - fill1) * half_qty - (entry + fill1) * half_qty * fee
                    closed_qty += half_qty
                    cur_stop = entry
                    partial_done = True
                if h[j] >= cur_stop:
                    rem = qty - closed_qty
                    fill2 = cur_stop * (1.0 + fee)
                    realized += (entry - fill2) * rem - (entry + fill2) * rem * fee
                    closed_qty = qty
                    exit_idx = j
                    break
                if l[j] <= tp2:
                    rem = qty - closed_qty
                    fill2 = tp2 * (1.0 + fee)
                    realized += (entry - fill2) * rem - (entry + fill2) * rem * fee
                    closed_qty = qty
                    exit_idx = j
                    break

        if closed_qty < qty:
            rem = qty - closed_qty
            exit_px = c[exit_idx]
            fill2 = exit_px * (1.0 - fee if side == "LONG" else 1.0 + fee)
            realized += ((fill2 - entry) * rem if side == "LONG" else (entry - fill2) * rem) - (entry + fill2) * rem * fee

        eq += realized
        pnls.append(realized)
        curve.append(eq)
        if realized > 0:
            wins += 1
        i = exit_idx + 1

    ca = np.array(curve)
    dd = ((ca - np.maximum.accumulate(ca)) / np.maximum.accumulate(ca)).min() * 100.0 if len(ca) > 1 else 0.0
    gw, gl = sum(x for x in pnls if x > 0), abs(sum(x for x in pnls if x < 0))
    pf = round(gw / gl, 2) if gl > 0 else (999.0 if gw > 0 else 0.0)
    return {
        "symbol": COIN,
        "days": days,
        "trades": len(pnls),
        "wr_pct": round(wins / len(pnls) * 100, 2) if pnls else 0.0,
        "ret_pct": round((eq - START_BALANCE) / START_BALANCE * 100, 2),
        "dd_pct": round(float(dd), 2),
        "pf": pf,
        "final_eq": round(eq, 2),
    }


# ===================== STATE & LIVE PAPER SCANNER =====================
def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            return json.load(f)
    return {
        "virtual_balance": START_BALANCE,
        "position": None,
        "history": [],
        "auto_trade_enabled": False,
        "mode": "PAPER",
    }


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def main():
    print(f"=== RBX AI Bot Started | ONLY {COIN} | 15m MTF OB | Risk 1.0% ===")
    state = load_state()
    fb_put("bot_control", {
        "coin": COIN,
        "timeframe": INTERVAL,
        "risk_pct": 1.0,
        "min_sl_pct": 1.0,
        "mode": "PAPER",
        "auto_trade_enabled": False,
        "status": "RUNNING",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })

    while True:
        try:
            times, arr = fetch_klines(COIN, INTERVAL, limit=400)
            o, h, l, c = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
            bias_1h = build_1h_ema200(times, c)
            price = float(c[-1])
            b_now = int(bias_1h[-1])
            i = len(c) - 1

            # Check manual control / reset from dashboard
            ctrl = fb_get("bot_control") or {}
            if ctrl.get("reset_balance"):
                state["virtual_balance"] = START_BALANCE
                state["position"] = None
                state["history"] = []
                save_state(state)
                ctrl["reset_balance"] = False
                fb_put("bot_control", ctrl)

            # Signal check on latest closed candle setup
            rng_hi = float(np.max(h[i - 16:i - 4]))
            rng_lo = float(np.min(l[i - 16:i - 4]))
            ob_hi, ob_lo = float(max(o[i - 2], c[i - 2])), float(min(o[i - 2], c[i - 2]))
            fee = (FEE_BPS + SLIP_BPS) / 10000.0

            signal = "WAIT"
            entry = stop = tp1 = tp2 = 0.0

            if b_now == 1 and c[i - 1] > rng_hi and l[i] <= ob_hi and h[i] >= ob_lo:
                signal = "LONG"
                entry = (0.5 * (ob_hi + ob_lo)) * (1.0 + fee)
                stop = min(float(np.min(l[i - 3:i + 1])) * 0.996, entry * (1.0 - MIN_SL_PCT))
                risk = abs(entry - stop)
                tp1 = entry + RR_PARTIAL * risk
                tp2 = entry + RR_FINAL * risk
            elif b_now == -1 and c[i - 1] < rng_lo and h[i] >= ob_lo and l[i] <= ob_hi:
                signal = "SHORT"
                entry = (0.5 * (ob_hi + ob_lo)) * (1.0 - fee)
                stop = max(float(np.max(h[i - 3:i + 1])) * 1.004, entry * (1.0 + MIN_SL_PCT))
                risk = abs(entry - stop)
                tp1 = entry - RR_PARTIAL * risk
                tp2 = entry - RR_FINAL * risk

            # Update unrealized PnL if paper position active
            unrealized = 0.0
            pos = state.get("position")
            if pos:
                qty = pos["qty"]
                if pos["side"] == "LONG":
                    unrealized = (price - pos["entry"]) * qty
                else:
                    unrealized = (pos["entry"] - price) * qty

            # Push live status to Firebase
            fb_put("live_status", {
                "coin": COIN,
                "price": round(price, 4),
                "bias_1h": "BULLISH" if b_now == 1 else ("BEARISH" if b_now == -1 else "NEUTRAL"),
                "signal": signal,
                "entry": round(entry, 4),
                "stop": round(stop, 4),
                "tp1": round(tp1, 4),
                "tp2": round(tp2, 4),
                "virtual_balance": round(state["virtual_balance"], 2),
                "unrealized_pnl": round(unrealized, 2),
                "active_position": pos,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            })

            print(f"[{datetime.now().strftime('%H:%M:%S')}] {COIN} ${price:.4f} | Bias:{b_now} | Sig:{signal} | Bal:${state['virtual_balance']:.2f}")
        except Exception as e:
            print(f"[LOOP ERR] {e}")

        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

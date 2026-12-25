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

# Firebase Realtime Database URL (Updated)
FIREBASE_URL = os.environ.get(
    "FIREBASE_URL",
    "https://rbxai-crypto-default-rtdb.firebaseio.com"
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
    print(f"=== Raju RBX AI Started | ONLY {COIN} | 15m MTF OB | Risk 1.0% ===")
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

            ctrl = fb_get("bot_control") or {}
            if ctrl.get("reset_balance"):
                state["virtual_balance"] = START_BALANCE
                state["position"] = None
                state["history"] = []
                save_state(state)
                ctrl["reset_balance"] = False
                fb_put("bot_control", ctrl)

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

            unrealized = 0.0
            pos = state.get("position")
            if pos:
                qty = pos["qty"]
                unrealized = (price - pos["entry"]) * qty if pos["side"] == "LONG" else (pos["entry"] - price) * qty

            payload = {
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
            }
            fb_put("live_status", payload)
            fb_put("rbxai_bot/live_status", payload)

            print(f"[{datetime.now().strftime('%H:%M:%S')}] {COIN} ${price:.4f} | Bias:{b_now} | Sig:{signal} | Bal:${state['virtual_balance']:.2f}")
        except Exception as e:
            print(f"[LOOP ERR] {e}")

        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()

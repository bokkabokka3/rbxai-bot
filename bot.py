# ... existing code ...
# 2.5 PRO: Added SUI, AVAX, LINK, ADA + Commodities (PAXG=Gold, XAG=Silver, WTI=Crude Oil)
SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT", "SUIUSDT", "AVAXUSDT", "LINKUSDT", "ADAUSDT", "PAXGUSDT", "XAGUSD", "CRUDEOIL"]

@app.route("/")
def home():
    return "RBXAI SMC+ICT Bot 2.5 (PRO + Commodities) is running 24/7!"
# ... existing code ...
def get_live_price(symbol):
    """Binance నుండి Crypto/Gold మరియు Commodities (Silver, Crude Oil) రియల్-టైమ్ ప్రైస్ తెస్తుంది"""
    if symbol in ("XAGUSD", "CRUDEOIL"):
        yahoo_map = {"XAGUSD": "SI=F", "CRUDEOIL": "CL=F"}
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_map[symbol]}?interval=5m&range=1d"
            res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
            if res.status_code == 200:
                price = res.json()["chart"]["result"][0]["meta"]["regularMarketPrice"]
                return float(price), "COMMODITY"
        except Exception:
            pass
        return None, None
    try:
        url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}"
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            src = "GOLD" if symbol == "PAXGUSDT" else "BINANCE"
            return float(res.json()["price"]), src
    except Exception:
        pass
    return None, None

def compute_radar_score(sym, price, data_ready, trend_ok, sweep_ok, bos_ok, fvg_ok, executed):
    """ప్రతి కాయిన్ మన సెటప్‌కి ఎంత పర్సంటేజ్ దగ్గరగా ఉందో (00% - 100%) లెక్కిస్తుంది"""
    if price is None:
        return {"pct": 0, "status": "Offline / N/A"}
    if executed or (trend_ok and sweep_ok and bos_ok and fvg_ok):
        return {"pct": 100, "status": "🔥 100% SIGNAL!"}
    score = 0
    status = "Scanning..."
    if data_ready:
        score = 10
        status = "Collecting"
    if trend_ok:
        score = 25
        status = "1h Trend OK"
    if trend_ok and sweep_ok:
        score = 50
        status = "Sweep Done"
    if trend_ok and sweep_ok and bos_ok:
        score = 75
        status = "BOS/CHoCH OK"
    if fvg_ok and score < 100:
        score = min(90, score + 15)
        status = "Waiting Entry"
    return {"pct": score, "status": status}

```python
import os
import time
import threading
import requests
from flask import Flask

# ==========================================================
# 1. FIREBASE CONFIGURATION
# మీ Firebase Realtime Database URL ను ఇక్కడ పేస్ట్ చేయండి
# (ఉదాహరణకు: https://your-project-default-rtdb.firebaseio.com)
# ==========================================================
FIREBASE_URL = os.environ.get("FIREBASE_URL", "https://YOUR-FIREBASE-PROJECT-default-rtdb.firebaseio.com").rstrip("/")

# Render.com లో బోట్ 24/7 ఆన్లైన్ లో ఉండటానికి చిన్న వెబ్ సర్వర్ (Flask)
app = Flask(__name__)

@app.route("/")
def home():
    return "RBXAI Crypto Bot is Running 24/7!"

def get_firebase_data(path):
    """Firebase నుండి డేటాను తెచ్చుకోవడానికి ఫంక్షన్"""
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
    try:
        url = f"{FIREBASE_URL}/{path}.json"
        requests.patch(url, json=data, timeout=10)
    except Exception as e:
        print(f"Firebase Write Error ({path}):", e)

def trading_bot_loop():
    """ప్రతి 5 సెకన్లకు ఒకసారి Firebase చెక్ చేసి ట్రేడింగ్ లాజిక్ రన్ చేసే లూప్"""
    print("RBXAI Bot Background Loop Started...")
    
    # డెమో/పేపర్ బ్యాలెన్స్ & PnL ట్రాకింగ్
    paper_balance = 100.00
    paper_pnl = 0.00

    while True:
        try:
            settings = get_firebase_data("rbxai_bot/settings")
            
            if settings:
                status = settings.get("status", "PAUSED")
                mode = settings.get("mode", "PAPER")
                panic_close = settings.get("panic_close", False)

                # 1. ఎమర్జెన్సీ PANIC CLOSE చెక్
                if panic_close:
                    print("PANIC CLOSE RECEIVED! Closing all trades and resetting flag...")
                    update_firebase_data("rbxai_bot/settings", {"panic_close": False, "status": "PAUSED"})
                
                # 2. బోట్ ACTIVE లో ఉంటే
                elif status == "ACTIVE":
                    print(f"[{mode} MODE] Bot is ACTIVE and scanning market...")
                    
                    # ఇక్కడ మీరు మీ అసలైన ట్రేడింగ్ స్ట్రాటజీని పెట్టవచ్చు
                    # ప్రస్తుతానికి మీ యాప్‌లో లైవ్‌గా పనిచేస్తుందో లేదో చూడటానికి
                    # stats ఫోల్డర్‌ను అప్‌డేట్ చేస్తున్నాము:
                    if mode == "PAPER":
                        update_firebase_data("rbxai_bot/stats", {
                            "pnl": f"${paper_pnl:.2f}",
                            "balance": f"${paper_balance:.2f}"
                        })
                else:
                    print(f"Bot is PAUSED (Mode: {mode})")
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
```

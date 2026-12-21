
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>RBXAI Crypto Terminal</title>
    <!-- Tailwind CSS for modern responsive UI -->
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body {
            font-family: 'Inter', sans-serif;
            background-color: #0b0e14;
            color: #e2e8f0;
        }
        .glass-card {
            background: #131722;
            border: 1px solid #1e2433;
        }
        .pulse-dot {
            animation: pulse 2s infinite;
        }
        @keyframes pulse {
            0%, 100% { opacity: 1; transform: scale(1); }
            50% { opacity: 0.4; transform: scale(0.85); }
        }
    </style>
</head>
<body class="min-h-screen pb-10">

    <!-- Top App Header -->
    <header class="sticky top-0 z-50 bg-[#0b0e14]/95 backdrop-blur-md border-b border-slate-800 px-4 py-3">
        <div class="max-w-3xl mx-auto flex items-center justify-between">
            <div class="flex items-center gap-2.5">
                <div class="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-500 to-indigo-600 flex items-center justify-center font-extrabold text-white shadow-lg shadow-blue-500/20">
                    R
                </div>
                <div>
                    <h1 class="text-base font-bold text-white leading-tight">RBXAI Crypto</h1>
                    <div class="flex items-center gap-1.5 text-[11px] font-medium">
                        <span id="connDot" class="w-2 h-2 rounded-full bg-emerald-400 pulse-dot"></span>
                        <span id="connText" class="text-emerald-400">Connecting Firebase...</span>
                    </div>
                </div>
            </div>
            <span id="modeBadge" class="px-2.5 py-1 rounded-full text-[11px] font-bold bg-sky-500/20 text-sky-400 border border-sky-500/30">
                PAPER
            </span>
        </div>
    </header>

    <main class="max-w-3xl mx-auto px-4 pt-4 space-y-4">

        <!-- Status Message Toast (No alert()) -->
        <div id="toastBox" class="hidden rounded-xl px-4 py-2.5 text-sm font-medium border transition-all"></div>

        <!-- Balance & PnL Card -->
        <section class="glass-card rounded-2xl p-4 shadow-xl">
            <div class="flex items-center justify-between mb-3">
                <span class="text-xs font-semibold text-slate-400 uppercase tracking-wider">Virtual / Account Stats</span>
                <span id="botStatusPill" class="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-slate-800 text-slate-300">
                    PAUSED
                </span>
            </div>
            <div class="grid grid-cols-2 gap-3">
                <div class="bg-[#0b0e14] rounded-xl p-3 border border-slate-800/80">
                    <div class="text-xs text-slate-400 mb-1">Balance</div>
                    <div id="balanceText" class="text-xl font-extrabold text-white">$100.00</div>
                </div>
                <div class="bg-[#0b0e14] rounded-xl p-3 border border-slate-800/80">
                    <div class="text-xs text-slate-400 mb-1">Total PnL</div>
                    <div id="pnlText" class="text-xl font-extrabold text-emerald-400">$0.00</div>
                </div>
            </div>
            <div class="mt-3 bg-[#0b0e14] rounded-xl p-3 border border-slate-800/80 flex items-center justify-between">
                <span class="text-xs text-slate-400">Active Trade</span>
                <span id="activeTradeText" class="text-xs font-bold text-amber-400 truncate max-w-[65%]">SCANNING MARKET...</span>
            </div>
        </section>

        <!-- Bot Controls -->
        <section class="glass-card rounded-2xl p-4 space-y-3">
            <div class="flex items-center justify-between">
                <span class="text-sm font-semibold text-white">Bot Engine Control</span>
                <button id="toggleBotBtn" onclick="toggleBotStatus()" class="px-4 py-2 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white transition active:scale-95">
                    START BOT
                </button>
            </div>
            <div class="grid grid-cols-2 gap-2.5">
                <button onclick="setMode('PAPER')" class="py-2.5 rounded-xl text-xs font-bold bg-sky-600 hover:bg-sky-500 text-white transition active:scale-95">
                    PAPER MODE
                </button>
                <button onclick="setMode('LIVE')" class="py-2.5 rounded-xl text-xs font-bold bg-emerald-700 hover:bg-emerald-600 text-white transition active:scale-95">
                    LIVE MODE
                </button>
            </div>
            <button onclick="triggerPanicClose()" class="w-full py-3 rounded-xl text-xs font-extrabold tracking-wide bg-rose-600 hover:bg-rose-500 text-white shadow-lg shadow-rose-900/30 transition active:scale-95">
                PANIC CLOSE ALL
            </button>
        </section>

        <!-- Live Crypto Pairs -->
        <section class="space-y-2">
            <div class="flex items-center justify-between px-1">
                <h2 class="text-xs font-bold text-slate-400 uppercase tracking-wider">Live Crypto Pairs</h2>
                <span class="text-[11px] text-slate-500">Tap to switch chart</span>
            </div>
            <div class="grid grid-cols-3 gap-2.5">
                <button onclick="loadChart('BINANCE:BTCUSDT', 'BTC/USDT')" class="coin-btn glass-card rounded-xl p-3 text-left hover:border-blue-500 transition active:scale-95">
                    <div class="text-xs font-bold text-white">BTC/USDT</div>
                    <div id="price-BTCUSDT" class="text-xs font-semibold text-emerald-400 mt-1">--</div>
                </button>
                <button onclick="loadChart('BINANCE:ETHUSDT', 'ETH/USDT')" class="coin-btn glass-card rounded-xl p-3 text-left hover:border-blue-500 transition active:scale-95">
                    <div class="text-xs font-bold text-white">ETH/USDT</div>
                    <div id="price-ETHUSDT" class="text-xs font-semibold text-emerald-400 mt-1">--</div>
                </button>
                <button onclick="loadChart('BINANCE:SOLUSDT', 'SOL/USDT')" class="coin-btn glass-card rounded-xl p-3 text-left hover:border-blue-500 transition active:scale-95">
                    <div class="text-xs font-bold text-white">SOL/USDT</div>
                    <div id="price-SOLUSDT" class="text-xs font-semibold text-emerald-400 mt-1">--</div>
                </button>
            </div>
        </section>

        <!-- Live Commodities (Gold, Silver, Crude Oil) -->
        <section class="space-y-2">
            <div class="flex items-center justify-between px-1">
                <h2 class="text-xs font-bold text-amber-400 uppercase tracking-wider">Live Commodities</h2>
                <span class="text-[11px] text-slate-500">Tap to view chart</span>
            </div>
            <div class="grid grid-cols-3 gap-2.5">
                <button onclick="loadChart('OANDA:XAUUSD', 'GOLD (XAU/USD)')" class="coin-btn glass-card rounded-xl p-3 text-left hover:border-amber-500 transition active:scale-95">
                    <div class="text-xs font-bold text-amber-300">GOLD</div>
                    <div class="text-[11px] font-medium text-slate-400 mt-1">XAU/USD</div>
                </button>
                <button onclick="loadChart('OANDA:XAGUSD', 'SILVER (XAG/USD)')" class="coin-btn glass-card rounded-xl p-3 text-left hover:border-slate-400 transition active:scale-95">
                    <div class="text-xs font-bold text-slate-200">SILVER</div>
                    <div class="text-[11px] font-medium text-slate-400 mt-1">XAG/USD</div>
                </button>
                <button onclick="loadChart('TVC:USOIL', 'CRUDE OIL (WTI)')" class="coin-btn glass-card rounded-xl p-3 text-left hover:border-sky-400 transition active:scale-95">
                    <div class="text-xs font-bold text-sky-300">CRUDE OIL</div>
                    <div class="text-[11px] font-medium text-slate-400 mt-1">USOIL / WTI</div>
                </button>
            </div>
        </section>

        <!-- Live TradingView Candlestick Chart (Reliable iframe Embed) -->
        <section class="glass-card rounded-2xl overflow-hidden shadow-xl">
            <div class="px-4 py-2.5 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2">
                <span id="chartTitle" class="text-xs font-bold text-white">BTC/USDT • 5m Live Chart</span>
                <div class="flex items-center gap-1">
                    <button onclick="setIntervalTime('1')" class="tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-slate-800 text-slate-300 hover:bg-blue-600 hover:text-white transition" data-tf="1">1m</button>
                    <button onclick="setIntervalTime('5')" class="tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-blue-600 text-white transition" data-tf="5">5m</button>
                    <button onclick="setIntervalTime('15')" class="tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-slate-800 text-slate-300 hover:bg-blue-600 hover:text-white transition" data-tf="15">15m</button>
                    <button onclick="setIntervalTime('60')" class="tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-slate-800 text-slate-300 hover:bg-blue-600 hover:text-white transition" data-tf="60">1h</button>
                    <button onclick="setIntervalTime('240')" class="tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-slate-800 text-slate-300 hover:bg-blue-600 hover:text-white transition" data-tf="240">4h</button>
                    <button onclick="setIntervalTime('D')" class="tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-slate-800 text-slate-300 hover:bg-blue-600 hover:text-white transition" data-tf="D">1D</button>
                </div>
            </div>
            <div class="w-full h-[460px] bg-[#131722]">
                <iframe
                    id="tv_chart_iframe"
                    src="https://s.tradingview.com/widgetembed/?symbol=BINANCE:BTCUSDT&interval=5&theme=dark&style=1&timezone=Asia%2FKolkata&locale=en&hidesidetoolbar=0&allow_symbol_change=1"
                    style="width: 100%; height: 100%; border: 0;"
                    allowfullscreen
                    loading="lazy">
                </iframe>
            </div>
        </section>

        <!-- Live SMC + ICT Bot Chat / Log -->
        <section class="glass-card rounded-2xl p-4">
            <div class="flex items-center justify-between mb-2">
                <h2 class="text-xs font-bold text-slate-400 uppercase tracking-wider">SMC + ICT Live Bot Log</h2>
                <span id="lastUpdateText" class="text-[10px] text-slate-500">Syncing...</span>
            </div>
            <div id="botLogBox" class="bg-[#0b0e14] border border-slate-800 rounded-xl p-3 text-xs font-mono text-sky-300 leading-relaxed min-h-[56px]">
                Waiting for live bot scan data...
            </div>
        </section>

    </main>

    <script>
        // మీ Firebase Realtime Database URL
        const FIREBASE_BASE_URL = "https://rbxai-crypto-default-rtdb.firebaseio.com";
        let currentStatus = "PAUSED";
        let currentMode = "PAPER";
        let currentTvSymbol = "BINANCE:BTCUSDT";
        let currentLabel = "BTC/USDT";
        let currentInterval = "5";

        // Toast notification (alert() బదులుగా)
        function showToast(message, isError = false) {
            const toast = document.getElementById("toastBox");
            if (!toast) return;
            toast.textContent = message;
            toast.className = isError
                ? "rounded-xl px-4 py-2.5 text-sm font-medium border bg-rose-500/20 text-rose-300 border-rose-500/40 transition-all"
                : "rounded-xl px-4 py-2.5 text-sm font-medium border bg-emerald-500/20 text-emerald-300 border-emerald-500/40 transition-all";
            setTimeout(() => {
                toast.className = "hidden";
            }, 3000);
        }

        // టైమ్‌ఫ్రేమ్ మార్చడానికి ఫంక్షన్
        function setIntervalTime(tf) {
            currentInterval = tf;
            document.querySelectorAll(".tf-btn").forEach(btn => {
                if (btn.dataset.tf === tf) {
                    btn.className = "tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-blue-600 text-white transition";
                } else {
                    btn.className = "tf-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-slate-800 text-slate-300 hover:bg-blue-600 hover:text-white transition";
                }
            });
            loadChart(currentTvSymbol, currentLabel);
        }

        // TradingView Live Chart iframe అప్‌డేట్ చేయడం (Crypto & Commodities)
        function loadChart(tvSymbol, label) {
            currentTvSymbol = tvSymbol;
            currentLabel = label || tvSymbol;
            const tfLabel = currentInterval === "D" ? "1D" : (currentInterval === "60" ? "1h" : (currentInterval === "240" ? "4h" : `${currentInterval}m`));
            document.getElementById("chartTitle").textContent = `${currentLabel} • ${tfLabel} Live Chart`;

            const iframe = document.getElementById("tv_chart_iframe");
            iframe.src = `https://s.tradingview.com/widgetembed/?symbol=${encodeURIComponent(tvSymbol)}&interval=${currentInterval}&theme=dark&style=1&timezone=Asia%2FKolkata&locale=en&hidesidetoolbar=0&allow_symbol_change=1`;
        }

        // Firebase నుండి ప్రతి 3 సెకన్లకు రియల్-టైమ్ డేటా తీసుకోవడం
        async function fetchBotData() {
            try {
                const res = await fetch(`${FIREBASE_BASE_URL}/rbxai_bot.json`);
                if (!res.ok) throw new Error("Firebase response error");
                const data = await res.json();

                document.getElementById("connDot").className = "w-2 h-2 rounded-full bg-emerald-400 pulse-dot";
                document.getElementById("connText").textContent = "Live Connected";
                document.getElementById("connText").className = "text-emerald-400";

                if (data && data.settings) {
                    currentStatus = data.settings.status || "PAUSED";
                    currentMode = data.settings.mode || "PAPER";

                    const pill = document.getElementById("botStatusPill");
                    const toggleBtn = document.getElementById("toggleBotBtn");
                    if (currentStatus === "ACTIVE") {
                        pill.textContent = "ACTIVE";
                        pill.className = "px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30";
                        toggleBtn.textContent = "PAUSE BOT";
                        toggleBtn.className = "px-4 py-2 rounded-xl text-xs font-bold bg-amber-600 hover:bg-amber-500 text-white transition active:scale-95";
                    } else {
                        pill.textContent = "PAUSED";
                        pill.className = "px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-slate-800 text-slate-300";
                        toggleBtn.textContent = "START BOT";
                        toggleBtn.className = "px-4 py-2 rounded-xl text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white transition active:scale-95";
                    }

                    const modeBadge = document.getElementById("modeBadge");
                    modeBadge.textContent = currentMode;
                    modeBadge.className = currentMode === "LIVE"
                        ? "px-2.5 py-1 rounded-full text-[11px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30"
                        : "px-2.5 py-1 rounded-full text-[11px] font-bold bg-sky-500/20 text-sky-400 border border-sky-500/30";
                }

                if (data && data.stats) {
                    const stats = data.stats;
                    if (stats.balance) document.getElementById("balanceText").textContent = stats.balance;
                    if (stats.pnl) {
                        const pnlEl = document.getElementById("pnlText");
                        pnlEl.textContent = stats.pnl;
                        pnlEl.className = stats.pnl.includes("-")
                            ? "text-xl font-extrabold text-rose-400"
                            : "text-xl font-extrabold text-emerald-400";
                    }
                    if (stats.active_trade) {
                        document.getElementById("activeTradeText").textContent = stats.active_trade;
                    }
                    if (stats.last_log) {
                        document.getElementById("botLogBox").textContent = stats.last_log;
                    }
                    if (stats.prices) {
                        ["BTCUSDT", "ETHUSDT", "SOLUSDT"].forEach(sym => {
                            if (stats.prices[sym]) {
                                const el = document.getElementById(`price-${sym}`);
                                if (el) el.textContent = stats.prices[sym];
                            }
                        });
                    }
                }

                const now = new Date();
                document.getElementById("lastUpdateText").textContent = `Updated ${now.toLocaleTimeString()}`;
            } catch (err) {
                document.getElementById("connDot").className = "w-2 h-2 rounded-full bg-rose-500";
                document.getElementById("connText").textContent = "Reconnecting...";
                document.getElementById("connText").className = "text-rose-400";
            }
        }

        // నేరుగా Binance Public API నుండి ప్రతి 3 సెకన్లకు లైవ్ ధరలు తీసుకురావడం
        async function fetchDirectCryptoPrices() {
            const symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT"];
            for (const sym of symbols) {
                try {
                    const res = await fetch(`https://api.binance.com/api/v3/ticker/24hr?symbol=${sym}`);
                    if (!res.ok) continue;
                    const d = await res.json();
                    const price = parseFloat(d.lastPrice);
                    const change = parseFloat(d.priceChangePercent);
                    const el = document.getElementById(`price-${sym}`);
                    if (el && !isNaN(price)) {
                        const formatted = price >= 1000
                            ? price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
                            : price.toFixed(2);
                        const sign = change >= 0 ? "+" : "";
                        el.textContent = `$${formatted} (${sign}${change.toFixed(2)}%)`;
                        el.className = change >= 0
                            ? "text-xs font-semibold text-emerald-400 mt-1"
                            : "text-xs font-semibold text-rose-400 mt-1";
                    }
                } catch (e) {
                    // నెట్‌వర్క్ ఎర్రర్ వస్తే Firebase ధరలను అలాగే ఉంచుతుంది
                }
            }
        }

        // Firebase settings అప్‌డేట్ చేయడం
        async function patchSettings(payload, message) {
            try {
                const res = await fetch(`${FIREBASE_BASE_URL}/rbxai_bot/settings.json`, {
                    method: "PATCH",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload)
                });
                if (!res.ok) throw new Error("Failed");
                showToast(message);
                fetchBotData();
            } catch (err) {
                showToast("Firebase update failed!", true);
            }
        }

        function toggleBotStatus() {
            const nextStatus = currentStatus === "ACTIVE" ? "PAUSED" : "ACTIVE";
            patchSettings({ status: nextStatus }, `Bot status set to ${nextStatus}`);
        }

        function setMode(mode) {
            patchSettings({ mode: mode }, `Switched to ${mode} MODE`);
        }

        function triggerPanicClose() {
            patchSettings({ panic_close: true, status: "PAUSED" }, "PANIC CLOSE sent! Closing all trades...");
        }

        // పేజీ లోడ్ అవ్వగానే లైవ్ సింక్ స్టార్ట్
        window.onload = function () {
            fetchBotData();
            fetchDirectCryptoPrices();
            setInterval(fetchBotData, 3000);
            setInterval(fetchDirectCryptoPrices, 3000);
        };
    </script>
</body>
</html>

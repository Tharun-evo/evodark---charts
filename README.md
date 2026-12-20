# EVODARK Charts

**EVODARK**

A complete charting, research and paper-trading platform for Indian markets (NSE, BSE, F&O) that runs on
your own computer. It looks and works like TradingView: charts, 60 drawing tools, indicators, multi-chart
layouts, bar replay, alerts, screener, heatmap, option chain and strategy backtesting.

**Two ways to get prices** (switch any time in Broker account → Connection):

| | **Free data** (default) | **Angel One API** |
|---|---|---|
| Setup | Nothing: works the moment it opens | Your own free SmartAPI keys |
| Prices | Delayed (Yahoo Finance) | Live, tick by tick |
| Covers | NSE / BSE stocks and main indices | Everything, incl. F&O, MCX, currency |
| Option chain, open interest, market depth | No | Yes |

- **No sign-up, no login.** Start it and the charts open straight away.
- **Your keys stay on your computer.** They are stored encrypted and sent only to Angel One.
- **Paper trading only.** Practice with ₹10,00,000 of virtual money. The app never places real orders.

![MWS Charts](docs/screenshots/01-chart.jpg)

---

## Contents
1. [Install (5 minutes)](#1-install-5-minutes)
2. [Price data: free or your own Angel One API](#2-price-data-free-or-your-own-angel-one-api)
3. [Tutorial: every feature, step by step](#3-tutorial-every-feature-step-by-step)
4. [Keyboard shortcuts](#4-keyboard-shortcuts)
5. [Getting updates](#5-getting-updates)
6. [Problems and fixes](#6-problems-and-fixes)
7. [For developers](#7-for-developers)

---

## 1. Install (5 minutes)

### Watch the video (Windows + Mac, step by step)
Press play below. The install video (4:44) covers Windows, Mac and connecting Angel One, explained slowly
with voice and subtitles. Turn the sound on, and use the full-screen button for a bigger view.

https://github.com/user-attachments/assets/04e061a4-5b95-4787-ac30-7b8e28697800

If the player doesn't load, [download the video file](docs/install-video.mp4) and open it on your computer.

Short version (35 seconds):

![How to install MWS Charts](docs/install.gif)

### Windows: step by step
1. **Install Python (one time).** Open https://www.python.org/downloads/ and click the small link
   **"Python 3.x.x"** under the yellow button (the standard installer). Open the downloaded file.
   **Tick "Add python.exe to PATH"** at the bottom, then click **Install Now**, then **Close**.
2. **Download MWS Charts.** On this GitHub page click the green **Code** button → **Download ZIP**.
   Open your **Downloads** folder, **right-click** `mws-charts-main.zip` → **Extract All** → **Extract**.
3. **Start it.** In the new folder **double-click `run.bat`**.
   - If Windows asks *"Do you want to run this file?"* click **Run**.
   - If you see *"Windows protected your PC"* click **More info** → **Run anyway**.
4. A black window opens. The first time it installs everything by itself (1–2 minutes).
   **Keep that window open.** Your browser opens MWS Charts by itself (or open http://127.0.0.1:8860).

### Mac: step by step
1. **Install Python (one time).** Open https://www.python.org/downloads/ and click **Download Python**.
   Open the downloaded file and click **Continue → Continue → Agree → Install** (type your Mac password if asked) → **Close**.
2. **Download MWS Charts.** On this GitHub page click **Code** → **Download ZIP**. In **Downloads**,
   double-click the zip if it's still a zip. It becomes the folder `mws-charts-main`.
3. **Open Terminal.** Press **Command + Space**, type **Terminal**, press **Enter**.
4. **Start it.** In Terminal type `bash` and **one space**, then **drag the file `run.sh`** from the folder into the
   Terminal window, and press **Enter**.
5. The first time it installs everything by itself (about 1 minute). **Keep the Terminal window open.**
   Your browser opens MWS Charts by itself (or open http://127.0.0.1:8860).

Works on Apple Silicon (M1–M4) and Intel Macs (macOS 12 or newer).

### Next time
- **Windows:** double-click `run.bat`.  **Mac:** Terminal → `bash ` → drag `run.sh` → Enter.
- **To stop:** close that black window / Terminal window (or press **Ctrl + C** in it).
- No account and no password: the charts open directly.

With git instead of ZIP: `git clone https://github.com/heysanjeevv/mws-charts.git`, then run `run.bat` / `bash run.sh`.

---

## 2. Price data: free or your own Angel One API

**Free data works straight away.** NSE / BSE stocks, the main indices, crypto and forex all show charts and
watchlist prices with no keys. Free Indian prices are **delayed** (they come from Yahoo Finance), and F&O, option
chain, open interest and MCX are not included. The bottom bar shows **Free data · delayed** while it is in use.

**For live prices and F&O, add your own Angel One API** (free). **Everyone uses their own API:** MWS Charts has no
shared account and no server of its own, so the data comes straight from Angel One to your computer, under your own
login. You need four things:

| What | Where to get it |
|---|---|
| **SmartAPI key** | Log in at https://smartapi.angelbroking.com → **My Apps → Create an App** → type **Trading**, any name, redirect URL `http://127.0.0.1` → copy the **API Key** |
| **Client code** | Your Angel One login ID (e.g. A123456) |
| **MPIN** | Your 4-digit Angel One PIN |
| **TOTP secret** | Angel One app / website → Profile → **Enable TOTP**. Below the QR code there is a text code of letters and numbers: that text is the TOTP secret (not the 6-digit number) |

Then in MWS Charts:
1. Click **Broker account** in the bottom bar.
2. Open the **Connection** tab.
3. Fill in SmartAPI key, Client code, MPIN and TOTP secret, then click **Connect Angel One**.

![Broker account](docs/screenshots/18-broker-account.jpg)

The app logs in once to check the details, then saves them **encrypted** on your computer (`data/` folder).
They are never shown again, never uploaded and never shared. The page reloads and the bottom status bar shows
**Angel One live**.

**Switching source:** Broker account → Connection → **Price data source** → pick **Free data** or **Angel One API** →
**Use this source**. Choose Free data any time you want to use the app without your keys.

---

## 3. Tutorial: every feature, step by step

### 3.1 The chart screen
![Chart](docs/screenshots/01-chart.jpg)

- **Top bar (left to right):** symbol search, compare (+), timeframes, chart type, **Indicators**, templates,
  **Alert**, **Replay**, undo/redo, layout, workspace name, search, settings, fullscreen, screenshot, light/dark theme.
- **Change symbol:** click the symbol name (or just start typing on the chart) and pick from NSE, BSE, F&O, indices,
  MCX, crypto and forex.
- **Timeframes:** seconds (e.g. 45s), 1m, 3m, 5m, 15m, 1h, D, W, M, plus any custom one from the ▾ menu.
  Star the ones you use and they stay on the bar.
- **SELL / BUY boxes** (top left of the chart) show live bid/ask. Click them for a one-click paper order.
- **Bottom:** quick ranges (1D, 5D, 1M … All), **Go to** a date, connection status, market open/closed, clock,
  % / log / auto scale.
- **Right side:** watchlist on top, symbol details below (day range, 52-week range, open, previous close, circuits).
- **Mouse:** scroll to zoom, drag to move, drag the price scale to stretch it, double-click the price scale to reset.

### 3.2 Drawing tools (60 tools)
![Drawing tools](docs/screenshots/02-drawing-tools.jpg)

- The left toolbar has trend lines, Fibonacci and Gann, patterns, positions (long/short with risk-reward),
  shapes, brush, text, notes, measure and zoom.
- **Right-click** (or press and hold) any toolbar button to see every tool in that group.
- Click the **★** next to a tool to add it to the **favourites bar** that floats on the chart.
- Bottom of the toolbar: magnet (snap to OHLC), stay in drawing mode, lock all, hide all, sync drawings to
  all charts, remove objects.
- Double-click any drawing to change its colour, style, levels and text.

### 3.3 Indicators
![Indicators](docs/screenshots/03-indicators.jpg)

- Click **Indicators** (or press `/`). Search, or browse by group: moving averages, momentum, trend, volatility,
  volume and more (41 built in).
- ★ marks favourites. **My scripts** holds indicators you wrote in the Script editor.
- On the chart, hover over an indicator's name to hide it, open settings or remove it.

### 3.4 Multi-chart layouts
![Layout picker](docs/screenshots/04-layout-picker.jpg)

- Click the **layout** button in the top bar: 1 to 16 charts, in every arrangement.
- **Sync in layout:** link symbol, interval, crosshair, time, date range and drawings across all charts.

![Four charts](docs/screenshots/05-multi-chart.jpg)

Click a chart to make it active: the top bar then controls that chart.

### 3.5 Ready-made watchlists
![Watchlists](docs/screenshots/08-ready-watchlists.jpg)

- Click the list name at the top of the watchlist (**Main ▾**).
- **Indices:** Nifty 50, Next 50, 100, 200, 500, Bank Nifty, Midcap, Smallcap, Microcap, F&O stocks.
  **Sectors:** Nifty IT, Bank, Pharma, Auto, FMCG, Metal and more. They are ready to use, with live prices.
- **New list…** makes your own. Use **+** to add symbols and drag to reorder.

### 3.6 Stock research report (score out of 100)
![Research report](docs/screenshots/06-research-report.jpg)

Open any stock on the **1D** chart and click **Full report**. You get:
- A **score out of 100** from 7 parts: business quality, growth, profitability, financial strength, valuation,
  momentum and ownership. Each part comes with a one-line reason.
- A **fair value range** and the model's view (Buy / Hold / Avoid).
- What the company does, plus key numbers in plain words: revenue, profit, margins, debt, ROE, ROCE, cash flow, PE vs sector.
- Technicals and pivot levels.

How the score is calculated: [docs/RESEARCH_SCORE.md](docs/RESEARCH_SCORE.md).

### 3.7 News and events on the chart
![News](docs/screenshots/07-news-events.jpg)

- Small **N** (news) and **E** (event) markers sit on the time axis, at the bar where they happened.
- Click **"5 news today"** (bottom left) or a marker to read: company news, events (results, dividends, board
  meetings) and **Sector & market** news.
- Each item is tagged **Positive / Negative / Neutral**, with "What this can mean" in simple words and the price
  reaction that followed. This is a rule-based reading, not a prediction. Details: [docs/NEWS_IMPACT.md](docs/NEWS_IMPACT.md).

### 3.8 Alerts
![Alert](docs/screenshots/09-alert-dialog.jpg)

- Click **Alert** (or press `Alt + A`), or right-click the chart at a price → Add alert.
- Conditions: price or any indicator *crossing*, *crossing up/down*, *greater/less than*, *entering/exiting a channel*.
- Trigger once or every time, cooldown, expiry, and a custom message.
- Alerts are checked **on the server**, so they still ring when the browser tab is closed (while the app is running).
  You get a sound plus a popup, and they're listed in the **Alerts** panel on the right.

### 3.9 Paper trading (practice with virtual money)
![Order panel](docs/screenshots/10-order-panel.jpg)

- Click **Trade** (top right) or the BUY/SELL boxes to open the **order panel**.
- Market, Limit and Stop orders; quantity by units or by **risk** (₹ you are ready to lose); Intraday (MIS) or
  delivery; **Take profit** and **Stop loss**; exact charges are shown before you place the order.
- On the chart you can **drag** an order, stop loss or target line to move it. P&L shows live on the position line.

![Paper trading](docs/screenshots/11-paper-trading.jpg)

The **Paper trading** tab (bottom) shows balance, equity, realised and unrealised P&L, charges and margin, with
**Positions, Orders, History, Account summary and Journal**. You start with ₹10,00,000 of virtual money.

### 3.10 Stock screener
![Screener](docs/screenshots/12-screener.jpg)

- Bottom bar → **Screener**. Pick an index (Nifty 50, 500, F&O…) and add filters with the pills
  (change %, price, volume, turnover, RSI, moving averages, technical rating…), then press **Run scan**.
- Views: Overview, Performance, Technicals, Heatmap. Click a column to sort; click a row to open the chart.

### 3.11 Heatmap
![Heatmap](docs/screenshots/13-heatmap.jpg)

Bottom bar → **Heatmap**. The whole index at a glance, grouped by sector, sized by turnover or volume,
coloured by % change. It shows advances and declines at the top. Click any block to open that chart.

### 3.12 Option chain
![Options](docs/screenshots/14-options.jpg)

Bottom bar → **Options**. Pick NIFTY, BANKNIFTY or any F&O stock and an expiry:
- Spot, future, **PCR, max pain, ATM IV, IV rank, days to expiry, lot size**.
- Calls and puts side by side with **delta, IV, OI, OI change, volume, LTP**. In-the-money strikes are shaded
  and the ATM row is highlighted.
- Click any LTP to open that option's chart. The **Strategy builder** tab draws the payoff of multi-leg strategies.

### 3.13 Strategy tester (backtesting)
![Strategy tester](docs/screenshots/15-strategy-tester.jpg)

- Make a strategy in **Strategy builder** (no code: "buy when RSI crosses 30…") or in the **Script editor**, then press **Backtest**.
- Results: net profit, number of trades, win %, profit factor, max drawdown, an equity curve with drawdown,
  **List of trades**, monthly returns and properties (capital, quantity, stop, target, trailing stop, charges).
- **Plot trades on chart** shows every entry and exit on the chart.
- Results use real Angel One historical candles, with slippage and charges included.

### 3.14 Script editor (write your own indicators and strategies)
![Script editor](docs/screenshots/16-script-editor.jpg)

- Bottom bar → **Script editor**. A Pine-like language: `input`, `plot`, `hline`, `crossover`, `signal`, `alert`,
  `barcolor`, `strategy.entry`, `strategy.close`, plus all built-in indicators (`rsi`, `ema`, `sma`, `atr`…).
- Ready examples are in the name menu: RSI Cross, EMA Trend Strategy, Bollinger Squeeze, Supertrend + Volume.
- **Run** checks the script, **Add to chart** draws it, **Backtest** sends it to the Strategy tester, **Save** keeps it.

### 3.15 Bar replay (practise on past data)
![Bar replay](docs/screenshots/17-bar-replay.jpg)

- Click **Replay** in the top bar, then click on the chart where you want to start.
- **Play / pause**, step one bar, speed (0.1x to 10x), and **1-second** updates inside each bar so candles build like
  real time. Use **Select bar** to jump to another date.
- You can paper-trade during replay with a separate replay account, so you can practise entries and exits.
- Crypto replays use real 1-second data.

### 3.16 More panels
- **Right side icons:** Watchlist, Alerts, Object tree (all drawings), AI chart assistant, Symbol details,
  Market depth (top 5 bid/ask), Trade, Economic calendar, News.
- **Bottom bar:** Screener, Strategy builder, Strategy tester, Paper trading, Broker account, Options, Heatmap,
  Script editor, Journal (trade notes), Portfolio, Console.
- **Market Lab** at http://127.0.0.1:8860/lab: Smart Money (live big-money flow in F&O stocks), Sector Map and
  Strategy Lab. It runs on the same keys.
- **Settings (gear):** chart colours, candle style, scales, timezone, watermark, and light/dark theme.
- **Workspace:** everything you set (layout, symbols, drawings, indicators) is saved automatically.

### 3.17 Forex, gold and silver (optional)
Live XAUUSD, XAGUSD and forex pairs come from your own **MetaTrader 5** (any broker, a demo account is fine):
install MT5, log in, copy `mt5/MWS_Feed.mq5` into MT5's `MQL5/Experts` folder, compile it and drag it onto any chart.
It only writes price files and never trades. On a Mac, `scripts/start_mt5_feed.sh` does this for you.
See [docs/GLOBAL_MARKETS.md](docs/GLOBAL_MARKETS.md).

---

## 4. Keyboard shortcuts
| Key | Action |
|---|---|
| Type any letter on the chart | Symbol search |
| `/` | Indicators |
| `Alt + A` | Create alert |
| `Alt + F` | Fib retracement |
| `Ctrl + K` | Command palette (every action by name) |
| `Ctrl + Z` / `Ctrl + Y` | Undo / redo |
| `Shift + click` on the chart | Measure |
| `Esc` | Cancel drawing / close dialog |
| Mouse wheel | Zoom; drag to move |

---

## 5. Getting updates
New features are pushed to this GitHub repo. To get them:
- **Downloaded with git:** open a terminal in the folder, run `git pull`, then start it again.
- **Downloaded as ZIP:** download the new ZIP and unzip it over the old folder. **Do not delete the `data` folder**:
  it holds your saved keys, layouts, drawings and paper trades.

---

## 6. Problems and fixes
| Problem | Fix |
|---|---|
| "Python not found" | Install Python (step 1). On Windows tick "Add to PATH". Then open a new window |
| "Port already in use" | MWS is already running in another window. Close it, or start with `MWS_PORT=8870 ./run.sh` |
| Angel One "invalid TOTP" | Use the **text code** behind the QR as the TOTP secret, not the 6-digit number |
| Chart says "rate limit" | Angel One allows a few history requests per second. Wait a few seconds |
| No live prices | Bottom bar shows **Free data · delayed**: free prices are delayed by design. For live prices add your Angel One API (section 2) |
| "Angel One API is selected but not connected" | Broker account → Connection: add your keys, or choose **Free data** and click **Use this source** |
| "F&O ... need live exchange data" | F&O, option chain and MCX need the Angel One API (section 2) |
| Page looks old after an update | Press `Ctrl + Shift + R` (Mac: `Cmd + Shift + R`) to reload |

More detail: [INSTALL.md](INSTALL.md) and [docs/USER_MANUAL.md](docs/USER_MANUAL.md).

Still stuck? Open an [issue](https://github.com/heysanjeevv/mws-charts/issues/new) and describe what you clicked and
what you saw (a screenshot helps). **Never post your API key, MPIN or TOTP secret** in an issue.

---

## 7. For developers
- **No login by default.** On 127.0.0.1 the app opens straight into the local owner account. Set `MWS_LOGIN=1`
  to turn the sign-in page back on. It also comes back automatically if the server listens on a network address
  (`MWS_HOST`), so nobody on a network can reach your account without a password.
- Optional settings go in `.env` (copy `.env.example`); none are required.
- Never commit `data/` or `.env` (`.gitignore` excludes them). Before pushing, run `.venv/bin/python scripts/secret_scan.py`.

| Area | Where |
|---|---|
| Chart engine (canvas, panes, scales, 22 chart types) | `web/js/core/` |
| 41 indicators | `web/js/indicators/` |
| 60 drawing tools | `web/js/drawings/` |
| App shell, layouts, replay, shortcuts | `web/js/app/` |
| Panels (watchlist, alerts, screener, options, tester…) | `web/js/app/panels/` |
| Strategy builder, backtester, MWS Script | `web/js/quant/` |
| Server: FastAPI, SQLite, Angel One, alerts, paper trading | `server/` |
| Market Lab (`/lab`) | `marketlab/` |

Docs: [ARCHITECTURE](docs/ARCHITECTURE.md) · [ANGEL_ONE](docs/ANGEL_ONE.md) · [API](docs/API.md) ·
[DEPLOY](docs/DEPLOY.md) · [SECURITY](docs/SECURITY.md) · [LICENSING](docs/LICENSING.md)

Tests:
```
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests/py -q
node --test tests/js/
```

Market data comes from your own Angel One account for your personal use. Paper trading is for practice
only. Nothing here is investment advice.

**Licence:** free for personal use, all rights reserved. See [LICENSE](LICENSE).

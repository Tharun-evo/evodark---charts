# EVODARK: install guide (step by step)

Full illustrated tutorial with every feature: see [README.md](README.md).

**Install video (Windows + Mac, step by step, 4:44).** Press play, turn the sound on:

https://github.com/user-attachments/assets/04e061a4-5b95-4787-ac30-7b8e28697800

If the player doesn't load, [download the video file](docs/install-video.mp4).

![How to install MWS Charts](docs/install.gif)

EVODARK

Everything runs on your own computer. Your Angel One keys stay on your computer
(stored encrypted) and are sent only to Angel One.

## 1. Install Python (one time)
- Download **Python 3.11 or newer** from https://www.python.org/downloads/
- Windows: on the first installer screen tick **"Add python.exe to PATH"**.
- Mac: run the downloaded installer, nothing else needed.

## 2. Download the project
Option A, with git:
```
git clone https://github.com/heysanjeevv/mws-charts.git
```
(the same link is shown on the GitHub page under the green **Code** button)

Option B, without git: on the GitHub page click **Code → Download ZIP**, then unzip it.

## 3. Start it
Open a terminal (Mac: Terminal app; Windows: Command Prompt) inside the project folder, then:
- Mac / Linux: open Terminal, type `bash ` (with a space), drag `run.sh` into the window, press Enter
- Windows: right-click the ZIP → Extract All first, then double-click `run.bat` (if Windows warns: Run / More info → Run anyway)

The first start takes 1–2 minutes (it installs the Python packages by itself).
Your browser opens MWS Charts by itself (or open http://127.0.0.1:8860). Keep the black / Terminal window open while you use it.
To stop it press **Ctrl + C** in the terminal. Start it the same way next time.

## 4. No account needed
There is no sign-up and no login: the charts open directly. Everything you set up (layouts, drawings,
watchlists, paper trades, your keys) is saved in the `data` folder on your computer.

## 5. Price data: free, or your own Angel One API for live prices
**Free data is on by default:** NSE / BSE stock and index charts and watchlists work with no keys (prices are
delayed; F&O, option chain and MCX are not included). For live prices and F&O, add your own Angel One API:

1. Log in at https://smartapi.angelbroking.com → **My Apps → Create an App**.
   Choose the **Trading** type, any app name, redirect URL `http://127.0.0.1`. Copy the **API Key**.
2. In your Angel One account enable **TOTP** (Angel One app / website → Profile → Enable TOTP).
   When it shows the QR code there is also a text code (letters and numbers): that text is your **TOTP secret**.
3. Your **client code** is your Angel One login ID; your **MPIN** is your 4-digit Angel One PIN.
4. In MWS Charts open the bottom tab **Broker account** → **Connection** tab → "Connect your Angel One account" and fill SmartAPI key, Client code, MPIN, TOTP secret → **Connect**.
   It checks them once with Angel One and saves them encrypted on your computer.

Done: charts, watchlist, screener, heatmap, Smart Money, alerts and paper trading now use your own account (live).
To go back to free data: Broker account → Connection → Price data source → **Free data** → **Use this source**.
Paper trading is practice only: the app never places real orders.

## 6. Getting updates
When a new version is published on GitHub:
- If you used git: open a terminal in the folder and run `git pull`, then start it again with `run.bat` (Windows) or `bash run.sh` (Mac).
- If you used the ZIP: download the new ZIP and unzip it over the old folder **without deleting the `data` folder**
  (that folder holds your saved keys, layouts and paper trades).

## Optional: forex, gold and silver
Live XAUUSD, XAGUSD and forex pairs come from your own **MetaTrader 5** (any broker, demo is fine):
install MT5, log in, copy `mt5/MWS_Feed.mq5` into MT5's `MQL5/Experts` folder, compile it, and drag it onto any chart
(it only writes price files, it never trades). See `docs/GLOBAL_MARKETS.md`.

## Problems?
- "Python not found": install Python (step 1) and open a new terminal.
- Port already in use: another copy is running; close it, or start with `MWS_PORT=8870 ./run.sh`.
- Angel One "invalid TOTP": the TOTP secret must be the text code behind the QR, not the 6-digit number.
- Charts show "rate limit": Angel One allows only a few history requests per second; wait a few seconds.

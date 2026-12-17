import json
import os
from datetime import timedelta

import pandas as pd
import requests
import yfinance as yf

BOT_TOKEN = os.environ["BOT_TOKEN"]   # from GitHub secrets
CHAT_ID = os.environ["CHAT_ID"]       # from GitHub secrets

SYMBOL = "GC=F"      # Gold futures, closest free data to XAUUSD
EMA_LENGTH = 50
NEAR_GAP = 3.0       # warn when price is this many dollars from the 50 EMA (0 = off)
MY_TIMEZONE = "America/Regina"
STATE_FILE = "state.json"

# name: (data interval, history to download, build 4H candles?, candle length)
TIMEFRAMES = {
    "30m": ("30m", "30d", False, timedelta(minutes=30)),
    "1H": ("60m", "90d", False, timedelta(hours=1)),
    "4H": ("60m", "90d", True, timedelta(hours=4)),
}


def send(msg):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, data={"chat_id": CHAT_ID, "text": msg}, timeout=15)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"cross": {}, "near": {}}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=1)


def closed_candles(close, build, length, now):
    if build:
        # keep finished 1 hour candles, then join them into 4 hour candles
        # (starting 18:00 New York time, when the gold session opens)
        close = close[close.index + timedelta(hours=1) <= now]
        close = close.resample("4h", offset="2h").last().dropna()
    # keep only candles that have fully closed
    return close[close.index + length <= now]


def check_cross(close, ema):
    prev_close, last_close = close.iloc[-2], close.iloc[-1]
    prev_ema, last_ema = ema.iloc[-2], ema.iloc[-1]
    if prev_close <= prev_ema and last_close > last_ema:
        return "ABOVE"
    if prev_close >= prev_ema and last_close < last_ema:
        return "BELOW"
    return None


def my_time(ts):
    return ts.tz_convert(MY_TIMEZONE).strftime("%d %b %I:%M %p")


def run_once():
    state = load_state()
    data = {}
    for name, (interval, period, build, length) in TIMEFRAMES.items():
        try:
            if interval not in data:
                df = yf.download(SYMBOL, period=period, interval=interval, progress=False)
                data[interval] = df["Close"].squeeze().dropna()
            raw = data[interval]
            now = pd.Timestamp.now(tz=raw.index.tz)
            price_now = raw.iloc[-1]          # latest price, candle still forming
            close = closed_candles(raw, build, length, now)
            if len(close) < EMA_LENGTH + 2:
                continue
            ema = close.ewm(span=EMA_LENGTH, adjust=False).mean()
            bar_key = close.index[-1].isoformat()
            ema_now = ema.iloc[-1]

            # 1) a candle CLOSED across the 50 EMA
            direction = check_cross(close, ema)
            if direction and state["cross"].get(name) != bar_key:
                closed_at = close.index[-1] + length
                send(
                    f"XAUUSD {name}: candle CLOSED {direction} 50 EMA\n"
                    f"Close {close.iloc[-1]:.2f} / EMA {ema_now:.2f}\n"
                    f"Closed at {my_time(closed_at)} (your time)"
                )
                state["cross"][name] = bar_key

            # 2) price is getting close to the 50 EMA (once per candle)
            gap = abs(price_now - ema_now)
            if NEAR_GAP > 0 and gap <= NEAR_GAP and state["near"].get(name) != bar_key:
                side = "above" if price_now > ema_now else "below"
                send(
                    f"XAUUSD {name}: price NEAR 50 EMA (${gap:.2f} {side})\n"
                    f"Price {price_now:.2f} / EMA {ema_now:.2f}"
                )
                state["near"][name] = bar_key
        except Exception as e:
            print(name, "error:", e)

    save_state(state)
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        send("Test run OK: the online gold EMA bot is working.")


if __name__ == "__main__":
    run_once()

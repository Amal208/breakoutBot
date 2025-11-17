import requests
import asyncio
import json
import os
from datetime import datetime, timezone
from binance.client import Client
from binance.enums import HistoricalKlinesType
from telegram import Bot
import time

# ===== CONFIG =====
TELEGRAM_TOKEN = "7838823091:AAEXMGY6kQVLK6h2XZgTU63vxTPkxmkD0zs"
CHAT_ID = "-1002915874071"

# Initialize clients
client = Client()
bot = Bot(token=TELEGRAM_TOKEN)

# ===== STATE TRACKING FILE =====
SEEN_COINS_FILE = "seen_daily_breakouts.json"

def load_seen_coins():
    """Load coins already alerted today"""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if not os.path.exists(SEEN_COINS_FILE):
        return {}
    try:
        with open(SEEN_COINS_FILE, "r") as f:
            data = json.load(f)
            return data.get(today, {})
    except:
        return {}

def save_seen_coin(symbol, timestamp):
    """Save coin as alerted today with timestamp"""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    data = {}
    if os.path.exists(SEEN_COINS_FILE):
        try:
            with open(SEEN_COINS_FILE, "r") as f:
                data = json.load(f)
        except:
            pass
    if today not in data:
        data[today] = {}
    data[today][symbol] = timestamp
    with open(SEEN_COINS_FILE, "w") as f:
        json.dump(data, f)

def get_yesterday_high(symbol):
    """Get yesterday's high price"""
    try:
        klines = client.get_historical_klines(
            symbol, Client.KLINE_INTERVAL_1DAY, "2 days ago UTC",
            klines_type=HistoricalKlinesType.FUTURES
        )
        if len(klines) < 2:
            return 0
        yesterday_kline = klines[-2]  # yesterday's candle
        return float(yesterday_kline[2])  # high price
    except Exception as e:
        print(f"❌ Error getting yesterday's high for {symbol}: {e}")
        return 0

# ===== TELEGRAM WRAPPER =====
async def send_telegram(msg: str):
    try:
        await bot.send_message(chat_id=CHAT_ID, text=msg, parse_mode="Markdown")
    except Exception as e:
        print(f"❌ Telegram send failed: {e}")

# ===== CALCULATE RSI(14) on 1H =====
def calculate_rsi(symbol):
    try:
        klines = client.get_historical_klines(
            symbol, Client.KLINE_INTERVAL_1HOUR, "15 hours ago UTC",
            klines_type=HistoricalKlinesType.FUTURES
        )
        if len(klines) < 15:
            return 0

        closes = [float(k[4]) for k in klines]
        gains = []
        losses = []

        for i in range(1, len(closes)):
            change = closes[i] - closes[i-1]
            gains.append(max(change, 0))
            losses.append(max(-change, 0))

        avg_gain = sum(gains[-14:]) / 14
        avg_loss = sum(losses[-14:]) / 14

        if avg_loss == 0:
            return 100

        rs = avg_gain / avg_loss
        rsi = 100 - (100 / (1 + rs))
        return round(rsi, 2)

    except Exception as e:
        print(f"❌ RSI calc failed: {e}")
        return 0

# ===== GET VALID SYMBOLS =====
def get_valid_symbols():
    try:
        info = client.futures_exchange_info()
        symbols = [s['symbol'] for s in info['symbols'] if s['status'] == 'TRADING']
        return set(symbols)
    except Exception as e:
        print(f"❌ Failed to fetch valid symbols: {e}")
        return set()

# ===== MAIN SIGNAL JOB =====
async def job():
    print("🔄 Checking for real-time daily breakout signals...")
    
    seen_coins = load_seen_coins()
    valid_symbols = get_valid_symbols()
    if not valid_symbols:
        print("❌ No valid symbols fetched. Skipping.")
        return

    try:
        tickers = client.futures_ticker()
        usdt_pairs = [t for t in tickers if t["symbol"].endswith("USDT") and t["symbol"] in valid_symbols]

        # Filter: high volume, real coins
        filtered_pairs = []
        for t in usdt_pairs:
            volume = float(t["quoteVolume"])
            price = float(t["lastPrice"])
            symbol = t["symbol"]

            if volume < 1_000_000:  # $1M+
                continue
            if price < 0.000001:
                continue
            if any(x in symbol for x in ["BEAR", "BULL", "UP", "DOWN", "HALF"]):
                continue

            filtered_pairs.append(t)

        # Sort by 24h change
        top_50 = sorted(filtered_pairs, key=lambda x: float(x["priceChangePercent"]), reverse=True)[:50]

        print(f"✅ Scanning {len(top_50)} high-volume pairs for real-time breakouts...")

        alert_count = 0
        for ticker in top_50:
            symbol = ticker["symbol"]
            current_price = float(ticker["lastPrice"])

            # Skip if already alerted today
            if symbol in seen_coins:
                continue

            # Get yesterday's high
            yesterday_high = get_yesterday_high(symbol)
            if yesterday_high == 0:
                continue

            # Check if current price crosses above yesterday's high
            if current_price > yesterday_high:
                # Calculate RSI
                rsi = calculate_rsi(symbol)

                # RSI Status
                if rsi < 30:
                    rsi_status = "🟢 Oversold"
                elif rsi > 70:
                    rsi_status = "🔴 Overbought"
                else:
                    rsi_status = "⚪ Neutral"

                # Send alert immediately
                msg = (
                    f"🚀 *REAL-TIME DAILY BREAKOUT*\n\n"
                    f"🔥 *{symbol}*\n"
                    f"💰 *Current Price:* {ticker['lastPrice']}\n"
                    f"📈 *24h Change:* {ticker['priceChangePercent']}%\n"
                    f"🎯 *Yesterday's High:* {yesterday_high}\n"
                    f"✅ *Crossed Above Yesterday's High!*\n"
                    f"📊 *RSI(1H):* {rsi} ({rsi_status})\n"
                    f"⏰ *Time:* {datetime.now(timezone.utc).strftime('%H:%M:%S UTC')}"
                )
                
                await send_telegram(msg)
                timestamp = datetime.now(timezone.utc).isoformat()
                save_seen_coin(symbol, timestamp)
                alert_count += 1
                print(f"✅ Alert sent for {symbol} at {timestamp}")

        if alert_count > 0:
            print(f"✅ Sent {alert_count} real-time breakout alerts.")

    except Exception as e:
        print(f"❌ Error in job: {e}")

# ===== SCHEDULER LOOP =====
async def main_loop():
    print("🚀 Binance Real-Time Breakout Bot Started")
    print("🔍 Scanning for coins crossing above yesterday's high in real-time")

    while True:
        await job()
        await asyncio.sleep(30)  # Check every 30 seconds for real-time detection

# ===== START BOT =====
if __name__ == "__main__":
    try:
        asyncio.run(main_loop())
    except KeyboardInterrupt:
        print("\n🛑 Bot stopped manually.")
    except Exception as e:
        print(f"💥 Critical error: {e}")

import requests, telebot, time, sqlite3, threading
from datetime import datetime

TOKEN = "8620442728:AAEHSrXqX4NJL0y7xmFHLzkqBO-PHB99bEA"
CHAT_ID = "1667242955"

bot = telebot.TeleBot(TOKEN)

BASE = "https://fapi.binance.com"
SOL = "SOLUSDT"
BTC = "BTCUSDT"

last_candle = None
last_market_alert = None
last_signal_time = 0
COOLDOWN_SECONDS = 7200

conn = sqlite3.connect("signals.db", check_same_thread=False)
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    time TEXT,
    signal TEXT,
    entry REAL,
    sl REAL,
    tp REAL,
    rsi REAL,
    activity TEXT,
    ai_note TEXT,
    confidence REAL,
    trend_strength TEXT
)
""")
conn.commit()

def get_klines(symbol, interval="1h", limit=100):
    url = BASE + "/fapi/v1/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    return requests.get(url, params=params, timeout=10).json()

def get_funding():
    data = requests.get(BASE + "/fapi/v1/fundingRate", params={"symbol": SOL, "limit": 1}, timeout=10).json()
    return float(data[0]["fundingRate"])

def get_oi():
    data = requests.get(BASE + "/fapi/v1/openInterest", params={"symbol": SOL}, timeout=10).json()
    return float(data["openInterest"])

def closes(data): return [float(x[4]) for x in data]
def highs(data): return [float(x[2]) for x in data]
def lows(data): return [float(x[3]) for x in data]
def volumes(data): return [float(x[5]) for x in data]
def avg(v): return sum(v) / len(v)

def ema(values, period):
    k = 2 / (period + 1)
    e = values[0]
    for price in values[1:]:
        e = price * k + e * (1 - k)
    return e

def rsi(values, period=14):
    gains, losses = [], []
    for i in range(1, period + 1):
        diff = values[-i] - values[-i - 1]
        gains.append(max(diff, 0))
        losses.append(abs(min(diff, 0)))
    ag = avg(gains)
    al = avg(losses)
    if al == 0: return 100
    rs = ag / al
    return 100 - (100 / (1 + rs))

def support_resistance(data, lookback=20):
    recent = data[-lookback-1:-1]
    return min(lows(recent)), max(highs(recent))

def market_activity(data):
    v, h, l = volumes(data[:-1]), highs(data[:-1]), lows(data[:-1])
    last_vol = v[-1]
    avg_vol = avg(v[-20:])
    last_range = h[-1] - l[-1]
    avg_range = avg([h[i] - l[i] for i in range(-20, 0)])

    score = 0
    reasons = []
    if last_vol > avg_vol * 1.5:
        score += 50
        reasons.append("volume naik")
    if last_range > avg_range * 1.3:
        score += 50
        reasons.append("volatility naik")

    if score >= 70: return "RAMAI", score, reasons
    if score >= 40: return "SEDANG", score, reasons
    return "SEPI", score, reasons

def trend_data(symbol, interval):
    data = get_klines(symbol, interval, 100)
    c = closes(data[:-1])
    e20 = ema(c[-30:], 20)
    e50 = ema(c[-55:], 50)
    return e20 > e50, e20 < e50, c[-1], e20, e50

def trend_strength(price, ema20, ema50):
    gap = abs(ema20 - ema50)
    pct = (gap / price) * 100

    if pct > 1.2: return "STRONG"
    if pct > 0.5: return "MEDIUM"
    return "WEAK"

def fake_breakout(signal, price, support, resistance):
    if signal == "LONG":
        if price < resistance:
            return False, "LONG belum breakout resistance"
        if price > resistance * 1.01:
            return False, "LONG telat, terlalu jauh dari breakout"
        return True, "LONG breakout valid"

    if signal == "SHORT":
        if price > support:
            return False, "SHORT belum breakdown support"
        if price < support * 0.99:
            return False, "SHORT telat, terlalu jauh dari breakdown"
        return True, "SHORT breakdown valid"

    return False, "No signal"

def confidence_score(btc_ok, sol_ok, mtf_ok, volume_ok, rsi_ok, activity, strength):
    score = 0
    if btc_ok: score += 15
    if sol_ok: score += 15
    if mtf_ok: score += 20
    if volume_ok: score += 15
    if rsi_ok: score += 15
    if activity == "RAMAI": score += 10
    elif activity == "SEDANG": score += 5
    if strength == "STRONG": score += 10
    elif strength == "MEDIUM": score += 5
    return score

def save_signal(signal, entry, sl, tp, rsi_value, activity, ai_note, confidence, strength):
    cursor.execute("""
    INSERT INTO signals (time, signal, entry, sl, tp, rsi, activity, ai_note, confidence, trend_strength)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        signal, entry, sl, tp, rsi_value, activity, ai_note, confidence, strength
    ))
    conn.commit()

@bot.message_handler(commands=["status"])
def status_cmd(message):
    bot.reply_to(message, "✅ SOL BOT ONLINE\nMode: SOL 1H + 2H confirmation")

@bot.message_handler(commands=["price"])
def price_cmd(message):
    sol = get_klines(SOL)
    btc = get_klines(BTC)
    bot.reply_to(message, f"📊 PRICE\nSOL: {float(sol[-1][4]):.2f}\nBTC: {float(btc[-1][4]):.2f}")

@bot.message_handler(commands=["market"])
def market_cmd(message):
    sol = get_klines(SOL)
    activity, score, reasons = market_activity(sol)
    bot.reply_to(message, f"""
🔥 MARKET STATUS

ACTIVITY : {activity}
SCORE : {score}%
REASON : {", ".join(reasons) if reasons else "belum ada"}

FUNDING : {get_funding()}
OPEN INTEREST : {round(get_oi(), 2)}
""")

@bot.message_handler(commands=["support"])
def support_cmd(message):
    sol = get_klines(SOL)
    s, r = support_resistance(sol)
    price = float(sol[-1][4])
    bot.reply_to(message, f"📌 SUPPORT / RESISTANCE\nSUPPORT: {s:.2f}\nRESISTANCE: {r:.2f}\nPRICE: {price:.2f}")

@bot.message_handler(commands=["history"])
def history_cmd(message):
    cursor.execute("SELECT time, signal, entry, sl, tp, confidence, trend_strength FROM signals ORDER BY id DESC LIMIT 5")
    rows = cursor.fetchall()
    if not rows:
        bot.reply_to(message, "Belum ada signal.")
        return
    text = "📚 LAST SIGNALS\n"
    for row in rows:
        text += f"\n{row[0]}\n{row[1]} | ENTRY {round(row[2],2)} | SL {round(row[3],2)} | TP {round(row[4],2)}\nCONF {row[5]}% | TREND {row[6]}\n---"
    bot.reply_to(message, text)

@bot.message_handler(commands=["help"])
def help_cmd(message):
    bot.reply_to(message, "/status /price /market /support /history /help")

def scanner():
    global last_candle, last_market_alert, last_signal_time

    while True:
        try:
            sol = get_klines(SOL, "1h", 100)
            btc = get_klines(BTC, "1h", 100)

            candle_time = sol[-2][0]
            activity, activity_score, activity_reasons = market_activity(sol)

            now_hour = datetime.now().hour
            if now_hour >= 19 and activity != "SEPI" and last_market_alert != candle_time:
                bot.send_message(CHAT_ID, f"🔥 MARKET ACTIVE ALERT\nACTIVITY: {activity}\nSCORE: {activity_score}%\nREASON: {', '.join(activity_reasons)}")
                last_market_alert = candle_time

            if candle_time == last_candle:
                time.sleep(300)
                continue

            last_candle = candle_time

            sol_close = closes(sol[:-1])
            btc_close = closes(btc[:-1])
            sol_vol = volumes(sol[:-1])

            price = sol_close[-1]
            sol_ema20 = ema(sol_close[-30:], 20)
            sol_ema50 = ema(sol_close[-55:], 50)
            btc_ema20 = ema(btc_close[-30:], 20)
            btc_ema50 = ema(btc_close[-55:], 50)

            sol_rsi = rsi(sol_close)
            volume = sol_vol[-1]
            avg_volume = avg(sol_vol[-20:])
            volume_ok = volume > avg_volume * 1.2

            support, resistance = support_resistance(sol)

            btc_bull = btc_ema20 > btc_ema50
            btc_bear = btc_ema20 < btc_ema50
            sol_bull = sol_ema20 > sol_ema50
            sol_bear = sol_ema20 < sol_ema50

            sol4_bull, sol4_bear, _, _, _ = trend_data(SOL, "2h")
            btc4_bull, btc4_bear, _, _, _ = trend_data(BTC, "2h")

            strength = trend_strength(price, sol_ema20, sol_ema50)

            signal = "WAIT"
            mtf_ok = False
            rsi_ok = False

            if btc_bull and sol_bull and btc4_bull and sol4_bull and sol_rsi > 55 and volume_ok and activity != "SEPI" and strength != "WEAK":
                signal = "LONG"
                mtf_ok = True
                rsi_ok = True

            elif btc_bear and sol_bear and btc4_bear and sol4_bear and sol_rsi < 45 and volume_ok and activity != "SEPI" and strength != "WEAK":
                signal = "SHORT"
                mtf_ok = True
                rsi_ok = True

            else:
                print("WAITING MOMENT...")
                time.sleep(300)
                continue

            if time.time() - last_signal_time < COOLDOWN_SECONDS:
                print("COOLDOWN ACTIVE...")
                time.sleep(300)
                continue

            valid, ai_note = fake_breakout(signal, price, support, resistance)
            if not valid:
                print("AI FILTER:", ai_note)
                time.sleep(300)
                continue

            if signal == "LONG":
                sl = support
                tp = price + ((price - sl) * 2)
            else:
                sl = resistance
                tp = price - ((sl - price) * 2)

            conf = confidence_score(
                btc_bull or btc_bear,
                sol_bull or sol_bear,
                mtf_ok,
                volume_ok,
                rsi_ok,
                activity,
                strength
            )

            funding = get_funding()
            oi = get_oi()

            save_signal(signal, price, sl, tp, sol_rsi, activity, ai_note, conf, strength)
            last_signal_time = time.time()

            msg = f"""
🚨 SOLUSDT SIGNAL 🚨

TYPE : {signal}

ENTRY : {round(price, 2)}
STOP LOSS : {round(sl, 2)}
TAKE PROFIT : {round(tp, 2)}
RR : 1:2

CONFIDENCE : {conf}%
TREND STRENGTH : {strength}

RSI : {round(sol_rsi, 2)}
ACTIVITY : {activity}
FUNDING : {funding}
OPEN INTEREST : {round(oi, 2)}

2H CONFIRMATION : VALID ✅

🤖 AI FILTER:
{ai_note}

💾 SAVED TO DATABASE
"""
            print(msg)
            bot.send_message(CHAT_ID, msg)

        except Exception as e:
            print("ERROR:", e)

        time.sleep(300)

threading.Thread(target=scanner, daemon=True).start()

print("SOL BOT ULTRA RUNNING ✅")
bot.infinity_polling()

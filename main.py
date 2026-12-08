import requests
import os
import csv
import json
import time
from datetime import datetime

# ============= Configuration =============
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = "362387912"
LOG_FILE = "trading_log.csv"
STATE_FILE = "last_state.json"
PORTFOLIO_FILE = "portfolio.json"

VIRTUAL_CASH = 1000.0
MAX_TRADES_PER_ASSET = 10

COINS = [
    ('BTCUSDT', 'BTC'),
    ('PAXGUSDT', 'PAXG'),
    ('ZECUSDT', 'ZEC'),
]

# === استراتيجية Smart Swing (هجينة ذكية) ===
RSI_PERIOD = 12                  # متوسط السرعة (ليس سريعاً جداً ولا بطيئاً)
BUY_RSI_THRESHOLD = 35           # شراء عند RSI < 35 (أسهل من 30)
SELL_RSI_THRESHOLD = 65          # بيع عند RSI > 65 (أسهل من 75)
TAKE_PROFIT_PCT = 5.0            # هدف ربح 5% (واقعي)
STOP_LOSS_PCT = -4.0             # وقف خسارة 4% (ضيق لكن آمن)
TRADE_SIZE = 50                  # حجم الصفقة $50
MIN_HOURS_BETWEEN_TRADES = 12    # 12 ساعة بين صفقات نفس العملة
TIME_STOP_HOURS = 24             # بيع إجباري بعد 24 ساعة

# ============= Telegram Bot =============
class TelegramBot:
    def __init__(self, token, chat_id):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
    
    def send(self, text):
        try:
            requests.post(self.url, json={"chat_id": self.chat_id, "text": text, "parse_mode": "HTML"}, timeout=10)
            return True
        except Exception as e:
            print(f"Telegram error: {e}")
            return False

# ============= Binance Vision API =============
def get_klines(symbol, interval='1h', limit=100):
    endpoints = [
        "https://data-api.binance.vision/api/v3/klines",
        "https://api1.binance.com/api/v3/klines",
        "https://api2.binance.com/api/v3/klines",
        "https://api3.binance.com/api/v3/klines",
    ]
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    
    for endpoint in endpoints:
        for attempt in range(2):
            try:
                response = requests.get(endpoint, params=params, timeout=30)
                if response.status_code == 200:
                    return response.json()
                if response.status_code in [429, 418]:
                    time.sleep(5)
            except:
                continue
    raise Exception(f"All endpoints failed for {symbol}")

# ============= Technical Indicators =============
def calculate_ema(prices, period):
    if len(prices) < period:
        return None
    multiplier = 2 / (period + 1)
    ema = prices[0]
    for price in prices[1:]:
        ema = (price - ema) * multiplier + ema
    return ema

def calculate_macd(prices):
    if len(prices) < 26:
        return None, None, None
    ema_12 = calculate_ema(prices, 12)
    ema_26 = calculate_ema(prices, 26)
    return ema_12 - ema_26, ema_12, ema_26

def calculate_rsi(prices, period=12):
    if len(prices) < period + 1:
        return 50.0
    gains, losses = [], []
    for i in range(1, len(prices)):
        change = prices[i] - prices[i-1]
        gains.append(max(0, change))
        losses.append(max(0, -change))
    avg_gain = sum(gains[-period:]) / period
    avg_loss = sum(losses[-period:]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

# ============= State & Portfolio =============
def load_state():
    if os.path.isfile(STATE_FILE):
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_state(state):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def load_portfolio():
    if os.path.isfile(PORTFOLIO_FILE):
        with open(PORTFOLIO_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    holdings, avg_buy_price, last_buy_price = {}, {}, {}
    last_buy_time, trades_count = {}, {}
    
    for _, coin_name in COINS:
        holdings[coin_name] = 0.0
        avg_buy_price[coin_name] = 0.0
        last_buy_price[coin_name] = 0.0
        last_buy_time[coin_name] = None
        trades_count[coin_name] = 0
    
    return {
        'cash': VIRTUAL_CASH,
        'holdings': holdings,
        'avg_buy_price': avg_buy_price,
        'last_buy_price': last_buy_price,
        'last_buy_time': last_buy_time,
        'trades_count': trades_count,
        'total_trades': 0,
        'start_date': datetime.now().strftime('%Y-%m-%d')
    }

def save_portfolio(portfolio):
    with open(PORTFOLIO_FILE, 'w', encoding='utf-8') as f:
        json.dump(portfolio, f, ensure_ascii=False, indent=2)

# ============= Smart Trading Logic =============
def execute_smart_trade(coin_name, price, portfolio, rsi, macd, ema_9):
    trade_action = "لا يوجد تداول"
    current_time = datetime.now()
    
    qty = portfolio['holdings'].get(coin_name, 0.0)
    
    # === منطق البيع الذكي ===
    if qty > 0:
        avg_price = portfolio['avg_buy_price'][coin_name]
        profit_pct = ((price - avg_price) / avg_price) * 100
        
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        hours_held = 0
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_held = (current_time - last_time).total_seconds() / 3600
        
        should_sell = False
        reason = ""
        
        # 1. Take Profit (+5%) - الهدف الرئيسي
        if profit_pct >= TAKE_PROFIT_PCT:
            should_sell = True
            reason = f"🎯 Take Profit (+{profit_pct:.2f}%)"
        # 2. Stop Loss (-4%) - حماية رأس المال
        elif profit_pct <= STOP_LOSS_PCT:
            should_sell = True
            reason = f"⚠️ Stop Loss ({profit_pct:.2f}%)"
        # 3. RSI مرتفع + ربح كافٍ - بيع ذكي
        elif rsi > SELL_RSI_THRESHOLD and profit_pct >= 1.5:
            should_sell = True
            reason = f"📈 RSI مرتفع ({rsi:.1f}) + ربح ({profit_pct:.2f}%)"
        # 4. Time Stop (24 ساعة) - لا نحبس المال
        elif hours_held >= TIME_STOP_HOURS and profit_pct > 0:
            should_sell = True
            reason = f"⏰ Time Stop ({hours_held:.0f}h, +{profit_pct:.2f}%)"
        # 5. MACD reversal + ربح - بيع مبكر ذكي
        elif macd is not None and macd < -20 and profit_pct >= 2.0:
            should_sell = True
            reason = f"📉 MACD سلبي + ربح ({profit_pct:.2f}%)"
        
        if should_sell:
            sell_value = qty * price
            profit = sell_value - (qty * avg_price)
            portfolio['cash'] += sell_value
            portfolio['holdings'][coin_name] = 0.0
            portfolio['avg_buy_price'][coin_name] = 0.0
            portfolio['total_trades'] += 1
            trade_action = f"بيع {reason} @ ${price:,.2f} (ربح/خسارة: ${profit:.2f})"
            return trade_action

    # === منطق الشراء الذكي ===
    if rsi < BUY_RSI_THRESHOLD and portfolio['cash'] >= TRADE_SIZE:
        # تحقق من عدم التكرار
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_since = (current_time - last_time).total_seconds() / 3600
            if hours_since < MIN_HOURS_BETWEEN_TRADES:
                return f"انتظار ({hours_since:.0f}h < {MIN_HOURS_BETWEEN_TRADES}h)"
        
        # تحقق من الحد الأقصى
        if portfolio['trades_count'].get(coin_name, 0) >= MAX_TRADES_PER_ASSET:
            return f"تجاوز الحد ({MAX_TRADES_PER_ASSET} صفقة)"
        
        qty_to_buy = TRADE_SIZE / price
        portfolio['holdings'][coin_name] = qty_to_buy
        portfolio['cash'] -= TRADE_SIZE
        portfolio['total_trades'] += 1
        portfolio['trades_count'][coin_name] = portfolio['trades_count'].get(coin_name, 0) + 1
        portfolio['avg_buy_price'][coin_name] = price
        portfolio['last_buy_price'][coin_name] = price
        portfolio['last_buy_time'][coin_name] = current_time.isoformat()
        
        trade_action = f"شراء Smart @ ${price:,.2f} (كمية: {qty_to_buy:.6f})"
        return trade_action

    return trade_action

def calculate_portfolio_value(portfolio, current_prices):
    current_value = portfolio['cash']
    holdings_value = 0.0
    for coin, qty in portfolio['holdings'].items():
        if qty > 0 and coin in current_prices:
            holdings_value += qty * current_prices[coin]
    total_value = current_value + holdings_value
    total_pnl = total_value - VIRTUAL_CASH
    pnl_pct = (total_pnl / VIRTUAL_CASH) * 100
    return total_value, total_pnl, pnl_pct

# ============= Main Analysis =============
def analyze():
    print("Running SMART SWING BOT...")
    
    last_state = load_state()
    portfolio = load_portfolio()
    coin_reports = []
    current_prices = {}
    new_state = {}
    errors = []
    
    for idx, (symbol, coin_name) in enumerate(COINS):
        print(f"\n--- {coin_name} ---")
        if idx > 0:
            time.sleep(3)
        
        try:
            # بيانات 1 ساعة (100 شمعة = ~4 أيام)
            klines = get_klines(symbol, interval='1h', limit=100)
            if not klines:
                raise Exception("No klines data")
            
            closes = [float(k[4]) for k in klines]
            price = closes[-1]
            current_prices[coin_name] = price
            
            rsi = calculate_rsi(closes, RSI_PERIOD)
            macd, ema_12, ema_26 = calculate_macd(closes)
            ema_9 = calculate_ema(closes[-20:], 9) if len(closes) >= 20 else None
            
            trade_action = execute_smart_trade(coin_name, price, portfolio, rsi, macd, ema_9)
            
            decision = "HOLD"
            if "شراء" in trade_action: decision = "BUY"
            elif "بيع" in trade_action: decision = "SELL"
            
            coin_reports.append({
                'name': coin_name, 'price': price, 'rsi': rsi,
                'decision': decision, 'trade_action': trade_action, 'error': None
            })
            
            new_state[coin_name] = {'price': price, 'rsi': rsi, 'macd': macd, 'decision': decision}
            print(f"✅ {coin_name}: ${price:,.2f} | RSI(12): {rsi:.1f} | {trade_action}")
            
        except Exception as e:
            error_msg = str(e)
            print(f"❌ {coin_name}: {error_msg}")
            errors.append(f"{coin_name}: {error_msg}")
            coin_reports.append({'name': coin_name, 'error': error_msg})
    
    save_state(new_state)
    save_portfolio(portfolio)
    
    total_value, total_pnl, pnl_pct = calculate_portfolio_value(portfolio, current_prices)
    
    tg = TelegramBot(TELEGRAM_TOKEN, CHAT_ID)
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M UTC')
    
    msg_lines = [f"🧠 <b>Smart Swing Bot Report (1h)</b>\n{'━' * 25}"]
    
    for report in coin_reports:
        if report.get('error'):
            msg_lines.append(f"\n⚠️ <b>{report['name']}:</b> خطأ - {report['error'][:60]}")
        else:
            emoji = "🟢" if report['decision'] == "BUY" else ("🔴" if report['decision'] == "SELL" else "🟡")
            msg_lines.append(f"\n{emoji} <b>{report['name']}:</b> ${report['price']:,.2f}")
            msg_lines.append(f"📊 RSI(12): {report['rsi']:.1f}")
            msg_lines.append(f"💼 {report['trade_action']}")
    
    if errors:
        msg_lines.append(f"\n{'━' * 25}")
        msg_lines.append(f"⚠️ <b>Errors:</b>")
        for err in errors:
            msg_lines.append(f"  • {err[:80]}")
    
    pnl_emoji = "🟢" if total_pnl >= 0 else "🔴"
    msg_lines.append(f"\n{'━' * 25}")
    msg_lines.append(f"💰 <b>Portfolio:</b> ${total_value:,.2f}")
    msg_lines.append(f"📈 <b>PnL:</b> {pnl_emoji} ${total_pnl:+,.2f} ({pnl_pct:+.2f}%)")
    msg_lines.append(f"🔄 <b>Trades:</b> {portfolio['total_trades']}")
    msg_lines.append(f"🎯 <b>Strategy:</b> Smart Swing (RSI12, TP+5%, SL-4%)")
    msg_lines.append(f"⏰ {timestamp}")
    
    msg = "\n".join(msg_lines)
    tg.send(msg)
    print(f"\n📊 Report sent")

if __name__ == "__main__":
    analyze()

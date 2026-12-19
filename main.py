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
FEE_PCT = 0.2

COINS = [
    ('BTCUSDT', 'BTC'),
    ('PAXGUSDT', 'PAXG'),
    ('ZECUSDT', 'ZEC'),
]

# === استراتيجية Smart Grid (تعمل مثل بوتات المنصات) ===
TRADE_SIZE = 50              # حجم كل شريحة $50
SELL_PROFIT_PCT = 2.5        # بيع الكل عند ربح 2.5%
BUY_DROP_PCT = -3.0          # شراء إضافي عند هبوط 3% عن آخر سعر
MAX_ADDITIONS = 3            # أقصى 3 إضافات لكل عملة (200$ إجمالي)
HARD_STOP_LOSS = -12.0       # خروج شامل عند خسارة 12% (حماية)
INITIAL_BUY_RSI = 45         # أول شراء فقط إذا RSI < 45 (لا تشترِ في القمة)

# ============= Telegram Bot =============
class TelegramBot:
    def __init__(self, token, chat_id):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
    
    def send(self, text):
        try:
            resp = requests.post(self.url, json={"chat_id": self.chat_id, "text": text, "parse_mode": "HTML"}, timeout=10)
            if resp.status_code != 200:
                print(f"Telegram rejected: {resp.text[:200]}")
                requests.post(self.url, json={"chat_id": self.chat_id, "text": text}, timeout=10)
            return resp.status_code == 200
        except Exception as e:
            print(f"Telegram error: {e}")
            return False

def sanitize(text):
    return str(text).replace('<', '&lt;').replace('>', '&gt;')

# ============= Binance Vision API =============
def get_klines(symbol, interval='1h', limit=300):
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

# ============= Technical Indicators (Wilder) =============
def calculate_ema(prices, period):
    if len(prices) < period:
        return None
    ema = sum(prices[:period]) / period
    multiplier = 2 / (period + 1)
    for price in prices[period:]:
        ema = (price - ema) * multiplier + ema
    return ema

def calculate_rsi(prices, period=12):
    if len(prices) < period + 1:
        return 50.0
    deltas = [prices[i] - prices[i-1] for i in range(1, len(prices))]
    gains = [max(0, d) for d in deltas]
    losses = [max(0, -d) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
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
            portfolio = json.load(f)
            if 'initial_value' not in portfolio:
                portfolio['initial_value'] = VIRTUAL_CASH
            if 'strategy_start_value' not in portfolio:
                portfolio['strategy_start_value'] = portfolio['cash']
            if 'total_cost' not in portfolio:
                portfolio['total_cost'] = {}
                for _, coin_name in COINS:
                    portfolio['total_cost'][coin_name] = 0.0
            else:
                for _, coin_name in COINS:
                    if coin_name not in portfolio['total_cost']:
                        portfolio['total_cost'][coin_name] = 0.0
            return portfolio
    
    holdings, avg_buy_price, last_buy_price = {}, {}, {}
    last_buy_time, trades_count, total_cost = {}, {}, {}
    for _, coin_name in COINS:
        holdings[coin_name] = 0.0
        avg_buy_price[coin_name] = 0.0
        last_buy_price[coin_name] = 0.0
        last_buy_time[coin_name] = None
        trades_count[coin_name] = 0
        total_cost[coin_name] = 0.0
    return {
        'cash': VIRTUAL_CASH,
        'holdings': holdings,
        'avg_buy_price': avg_buy_price,
        'last_buy_price': last_buy_price,
        'last_buy_time': last_buy_time,
        'trades_count': trades_count,
        'total_cost': total_cost,
        'total_trades': 0,
        'initial_value': VIRTUAL_CASH,
        'strategy_start_value': VIRTUAL_CASH,
        'strategy_start_date': datetime.now().strftime('%Y-%m-%d'),
        'start_date': datetime.now().strftime('%Y-%m-%d')
    }

def save_portfolio(portfolio):
    with open(PORTFOLIO_FILE, 'w', encoding='utf-8') as f:
        json.dump(portfolio, f, ensure_ascii=False, indent=2)

# ============= Smart Grid Logic =============
def do_buy(coin_name, price, portfolio, label):
    qty_to_buy = TRADE_SIZE / price
    buy_fee = TRADE_SIZE * (FEE_PCT / 100)
    total_buy_cost = TRADE_SIZE + buy_fee
    old_qty = portfolio['holdings'].get(coin_name, 0.0)
    old_cost = portfolio['total_cost'].get(coin_name, 0.0)
    new_qty = old_qty + qty_to_buy
    new_cost = old_cost + total_buy_cost
    new_avg = new_cost / new_qty if new_qty > 0 else price
    portfolio['holdings'][coin_name] = new_qty
    portfolio['cash'] -= total_buy_cost
    portfolio['total_trades'] += 1
    portfolio['trades_count'][coin_name] = portfolio['trades_count'].get(coin_name, 0) + 1
    portfolio['avg_buy_price'][coin_name] = new_avg
    portfolio['total_cost'][coin_name] = new_cost
    portfolio['last_buy_price'][coin_name] = price
    portfolio['last_buy_time'][coin_name] = datetime.now().isoformat()
    return f"{label} @ ${price:,.2f} (كمية: {qty_to_buy:.6f}, عمولة ${buy_fee:.2f}, متوسط: ${new_avg:,.2f})"

def do_sell(coin_name, price, portfolio, reason):
    qty = portfolio['holdings'][coin_name]
    total_cost = portfolio['total_cost'].get(coin_name, 0.0)
    sell_value = qty * price
    sell_fee = sell_value * (FEE_PCT / 100)
    sell_value_after_fee = sell_value - sell_fee
    profit = sell_value_after_fee - total_cost
    portfolio['cash'] += sell_value_after_fee
    portfolio['holdings'][coin_name] = 0.0
    portfolio['avg_buy_price'][coin_name] = 0.0
    portfolio['total_cost'][coin_name] = 0.0
    portfolio['trades_count'][coin_name] = 0
    portfolio['last_buy_price'][coin_name] = 0.0
    portfolio['total_trades'] += 1
    return f"بيع {reason} @ ${price:,.2f} (ربح/خسارة: ${profit:+.2f}, عمولة ${sell_fee:.2f})"

def execute_grid_trade(coin_name, price, portfolio, rsi):
    qty = portfolio['holdings'].get(coin_name, 0.0)
    additions = max(0, portfolio['trades_count'].get(coin_name, 0) - 1)
    
    # === لا يوجد مركز: شراء أولي عند RSI معقول ===
    if qty <= 0:
        if rsi < INITIAL_BUY_RSI and portfolio['cash'] >= (TRADE_SIZE * 1.01):
            return do_buy(coin_name, price, portfolio, "🟢 شراء أولي")
        return "لا يوجد تداول (بانتظار RSI منخفض)"
    
    # === يوجد مركز: منطق الشبكة ===
    avg_price = portfolio['avg_buy_price'][coin_name]
    last_price = portfolio['last_buy_price'].get(coin_name, avg_price)
    profit_pct = ((price - avg_price) / avg_price) * 100
    
    # 1. بيع بربح (الهدف: 2.5%)
    if profit_pct >= SELL_PROFIT_PCT:
        return do_sell(coin_name, price, portfolio, f"🎯 ربح الشبكة (+{profit_pct:.2f}%)")
    
    # 2. خروج شامل (حماية: -12%)
    if profit_pct <= HARD_STOP_LOSS:
        return do_sell(coin_name, price, portfolio, f"⚠️ خروج شامل ({profit_pct:.2f}%)")
    
    # 3. شراء إضافي عند هبوط 3% عن آخر سعر (DCA)
    drop_from_last = ((price - last_price) / last_price) * 100
    if drop_from_last <= BUY_DROP_PCT and additions < MAX_ADDITIONS and portfolio['cash'] >= (TRADE_SIZE * 1.01):
        return do_buy(coin_name, price, portfolio, f"📉 إضافة ({additions+1}/{MAX_ADDITIONS}, هبوط {drop_from_last:.1f}%)")
    
    return f"مراقبة (ربح {profit_pct:+.2f}%, إضافات {additions}/{MAX_ADDITIONS})"

def calculate_portfolio_value(portfolio, current_prices):
    current_value = portfolio['cash']
    holdings_value = 0.0
    for coin, qty in portfolio['holdings'].items():
        if qty > 0 and coin in current_prices:
            holdings_value += qty * current_prices[coin]
    total_value = current_value + holdings_value
    initial_value = portfolio.get('initial_value', VIRTUAL_CASH)
    total_pnl = total_value - initial_value
    total_pnl_pct = (total_pnl / initial_value) * 100
    strategy_start = portfolio.get('strategy_start_value', initial_value)
    strategy_pnl = total_value - strategy_start
    strategy_pnl_pct = (strategy_pnl / strategy_start) * 100
    return total_value, total_pnl, total_pnl_pct, strategy_pnl, strategy_pnl_pct

# ============= Main Analysis =============
def analyze():
    print("Running SMART GRID BOT...")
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
            klines = get_klines(symbol, interval='1h', limit=300)
            if not klines:
                raise Exception("No klines data")
            closes = [float(k[4]) for k in klines]
            price = closes[-1]
            current_prices[coin_name] = price
            rsi = calculate_rsi(closes, 12)
            
            trade_action = execute_grid_trade(coin_name, price, portfolio, rsi)
            
            decision = "HOLD"
            if "شراء" in trade_action: decision = "BUY"
            elif "بيع" in trade_action: decision = "SELL"
            
            qty = portfolio['holdings'].get(coin_name, 0.0)
            avg_p = portfolio['avg_buy_price'].get(coin_name, 0.0)
            additions = max(0, portfolio['trades_count'].get(coin_name, 0) - 1)
            if qty > 0:
                profit_now = ((price - avg_p) / avg_p) * 100
                grid_status = f"المركز: {qty:.6f} | المتوسط: ${avg_p:,.2f} | ربح الآن: {profit_now:+.2f}% | إضافات: {additions}/{MAX_ADDITIONS}"
            else:
                grid_status = "لا يوجد مركز (بانتظار فرصة)"
            
            coin_reports.append({
                'name': coin_name, 'price': price, 'rsi': rsi,
                'decision': decision, 'trade_action': trade_action,
                'grid_status': grid_status, 'error': None
            })
            new_state[coin_name] = {'price': price, 'rsi': rsi, 'decision': decision}
            print(f"✅ {coin_name}: ${price:,.2f} | RSI: {rsi:.1f} | {trade_action}")
        except Exception as e:
            error_msg = str(e)
            print(f"❌ {coin_name}: {error_msg}")
            errors.append(f"{coin_name}: {error_msg}")
            coin_reports.append({'name': coin_name, 'error': error_msg})
    
    save_state(new_state)
    save_portfolio(portfolio)
    total_value, total_pnl, total_pnl_pct, strategy_pnl, strategy_pnl_pct = calculate_portfolio_value(portfolio, current_prices)
    
    tg = TelegramBot(TELEGRAM_TOKEN, CHAT_ID)
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M UTC')
    msg_lines = [f"🕸️ <b>Smart Grid Bot Report</b>\n{'━' * 25}"]
    for report in coin_reports:
        if report.get('error'):
            msg_lines.append(f"\n⚠️ <b>{report['name']}:</b> خطأ - {sanitize(report['error'][:60])}")
        else:
            if report['decision'] == "BUY":
                emoji = "🟢"
            elif report['decision'] == "SELL":
                emoji = "🔴"
            else:
                emoji = "🟡"
            msg_lines.append(f"\n{emoji} <b>{report['name']}:</b> ${report['price']:,.2f}")
            msg_lines.append(f"📊 RSI(12): {report['rsi']:.1f}")
            msg_lines.append(f"💼 {sanitize(report['trade_action'])}")
            msg_lines.append(f"🕸️ {sanitize(report['grid_status'])}")
    if errors:
        msg_lines.append(f"\n{'━' * 25}")
        msg_lines.append(f"⚠️ <b>Errors:</b>")
        for err in errors:
            msg_lines.append(f"  • {sanitize(err[:80])}")
    pnl_emoji = "🟢" if total_pnl >= 0 else "🔴"
    strategy_emoji = "🟢" if strategy_pnl >= 0 else "🔴"
    initial_value = portfolio.get('initial_value', VIRTUAL_CASH)
    msg_lines.append(f"\n{'━' * 25}")
    msg_lines.append(f"💰 <b>Portfolio:</b> ${total_value:,.2f}")
    msg_lines.append(f"🏦 <b>Original Capital:</b> ${initial_value:,.2f}")
    msg_lines.append(f"📊 <b>Total PnL (الحقيقة):</b> {pnl_emoji} ${total_pnl:+,.2f} ({total_pnl_pct:+.2f}%)")
    msg_lines.append(f"🆕 <b>New Strategy PnL:</b> {strategy_emoji} ${strategy_pnl:+,.2f} ({strategy_pnl_pct:+.2f}%)")
    if total_pnl < 0 and strategy_pnl > 0:
        recovery_pct = (strategy_pnl / abs(total_pnl)) * 100
        msg_lines.append(f"🔄 <b>Recovery:</b> {recovery_pct:.1f}% من الخسارة تعوضت")
    msg_lines.append(f"🔄 <b>Trades:</b> {portfolio['total_trades']}")
    msg_lines.append(f"🕸️ <b>Strategy:</b> Smart Grid (شراء كل -3%, بيع عند +2.5%, حماية -12%)")
    msg_lines.append(f"⏰ {timestamp}")
    msg = "\n".join(msg_lines)
    success = tg.send(msg)
    print(f"\n📊 Report sent: {success}")

if __name__ == "__main__":
    analyze()

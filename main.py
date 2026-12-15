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
MAX_TRADES_PER_ASSET = 999999
FEE_PCT = 0.2

COINS = [
    ('BTCUSDT', 'BTC'),
    ('PAXGUSDT', 'PAXG'),
    ('ZECUSDT', 'ZEC'),
]

# === استراتيجية Smart Swing v2 ===
RSI_PERIOD = 12
BUY_RSI_THRESHOLD = 35
SELL_RSI_THRESHOLD = 65
TAKE_PROFIT_PCT = 5.0
STOP_LOSS_PCT = -4.0
TRADE_SIZE = 50
MIN_HOURS_BETWEEN_TRADES = 12
TIME_STOP_HOURS = 24
MACD_SELL_PCT = -0.5
TREND_EMA_PERIOD = 50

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
                # محاولة بديلة بدون HTML
                requests.post(self.url, json={"chat_id": self.chat_id, "text": text}, timeout=10)
            return resp.status_code == 200
        except Exception as e:
            print(f"Telegram error: {e}")
            return False

def sanitize(text):
    """حماية النصوص الديناميكية من كسر HTML"""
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

def calculate_macd(prices):
    if len(prices) < 26:
        return None, None, None
    ema_12 = calculate_ema(prices, 12)
    ema_26 = calculate_ema(prices, 26)
    return ema_12 - ema_26, ema_12, ema_26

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

# ============= Smart Trading Logic v2 =============
def execute_smart_trade(coin_name, price, portfolio, rsi, macd, ema_50):
    trade_action = "لا يوجد تداول"
    current_time = datetime.now()
    
    qty = portfolio['holdings'].get(coin_name, 0.0)
    
    # === منطق البيع ===
    if qty > 0:
        total_cost = portfolio['total_cost'].get(coin_name, 0.0)
        true_avg_price = total_cost / qty if qty > 0 else 0
        profit_pct = ((price - true_avg_price) / true_avg_price) * 100 if true_avg_price > 0 else 0
        
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        hours_held = 0
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_held = (current_time - last_time).total_seconds() / 3600
        
        should_sell = False
        reason = ""
        
        if profit_pct >= TAKE_PROFIT_PCT:
            should_sell = True
            reason = f"🎯 Take Profit (+{profit_pct:.2f}%)"
        elif profit_pct <= STOP_LOSS_PCT:
            should_sell = True
            reason = f"⚠️ Stop Loss ({profit_pct:.2f}%)"
        elif rsi > SELL_RSI_THRESHOLD and profit_pct >= 1.5:
            should_sell = True
            reason = f"📈 RSI مرتفع ({rsi:.1f}) + ربح ({profit_pct:.2f}%)"
        elif hours_held >= TIME_STOP_HOURS and profit_pct > 0:
            should_sell = True
            reason = f"⏰ Time Stop ({hours_held:.0f}h, +{profit_pct:.2f}%)"
        elif macd is not None and (macd / price * 100) < MACD_SELL_PCT and profit_pct >= 2.0:
            should_sell = True
            reason = f"📉 MACD سلبي ({macd/price*100:.2f}%) + ربح ({profit_pct:.2f}%)"
        
        if should_sell:
            sell_value = qty * price
            sell_fee = sell_value * (FEE_PCT / 100)
            sell_value_after_fee = sell_value - sell_fee
            profit = sell_value_after_fee - total_cost
            portfolio['cash'] += sell_value_after_fee
            portfolio['holdings'][coin_name] = 0.0
            portfolio['avg_buy_price'][coin_name] = 0.0
            portfolio['total_cost'][coin_name] = 0.0
            portfolio['total_trades'] += 1
            trade_action = f"بيع {reason} @ ${price:,.2f} (ربح/خسارة: ${profit:+.2f}, عمولة ${sell_fee:.2f})"
            return trade_action

    # === منطق الشراء v2 (مع فلتر الاتجاه) ===
    if rsi < BUY_RSI_THRESHOLD and portfolio['cash'] >= (TRADE_SIZE * 1.01):
        # فلتر الاتجاه: لا تشتري في اتجاه هابط
        if ema_50 is not None and price < ema_50:
            return f"⛔ تجاهل (اتجاه هابط: السعر ${price:,.0f} تحت EMA50 ${ema_50:,.0f})"
        
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_since = (current_time - last_time).total_seconds() / 3600
            if hours_since < MIN_HOURS_BETWEEN_TRADES:
                return f"انتظار (مرّت {hours_since:.0f}h فقط، المطلوب {MIN_HOURS_BETWEEN_TRADES}h)"
        
        if portfolio['trades_count'].get(coin_name, 0) >= MAX_TRADES_PER_ASSET:
            return f"تجاوز الحد ({MAX_TRADES_PER_ASSET} صفقة)"
        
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
        portfolio['last_buy_time'][coin_name] = current_time.isoformat()
        
        trend_info = ""
        if ema_50 is not None:
            trend_info = f" (EMA50: ${ema_50:,.0f})"
        trade_action = f"شراء Smart @ ${price:,.2f} (كمية: {qty_to_buy:.6f}, عمولة ${buy_fee:.2f}){trend_info}"
        return trade_action

    return trade_action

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
    print("Running SMART SWING BOT v2 (with Trend Filter + HTML Fix)...")
    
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
            
            rsi = calculate_rsi(closes, RSI_PERIOD)
            macd, ema_12, ema_26 = calculate_macd(closes)
            ema_50 = calculate_ema(closes, TREND_EMA_PERIOD) if len(closes) >= TREND_EMA_PERIOD else None
            
            trade_action = execute_smart_trade(coin_name, price, portfolio, rsi, macd, ema_50)
            
            decision = "HOLD"
            if "شراء" in trade_action: decision = "BUY"
            elif "بيع" in trade_action: decision = "SELL"
            elif "تجاهل" in trade_action: decision = "BLOCKED"
            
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
    
    total_value, total_pnl, total_pnl_pct, strategy_pnl, strategy_pnl_pct = calculate_portfolio_value(portfolio, current_prices)
    
    tg = TelegramBot(TELEGRAM_TOKEN, CHAT_ID)
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M UTC')
    
    msg_lines = [f"🧠 <b>Smart Swing Bot v2 (1h)</b>\n{'━' * 25}"]
    
    for report in coin_reports:
        if report.get('error'):
            msg_lines.append(f"\n⚠️ <b>{report['name']}:</b> خطأ - {sanitize(report['error'][:60])}")
        else:
            if report['decision'] == "BUY":
                emoji = "🟢"
            elif report['decision'] == "SELL":
                emoji = "🔴"
            elif report['decision'] == "BLOCKED":
                emoji = "⛔"
            else:
                emoji = "🟡"
            msg_lines.append(f"\n{emoji} <b>{report['name']}:</b> ${report['price']:,.2f}")
            msg_lines.append(f"📊 RSI(12): {report['rsi']:.1f}")
            msg_lines.append(f"💼 {sanitize(report['trade_action'])}")
    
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
    msg_lines.append(f"🎯 <b>Strategy:</b> Smart Swing v2 (Trend Filter + Fee 0.2%)")
    msg_lines.append(f"⏰ {timestamp}")
    
    msg = "\n".join(msg_lines)
    success = tg.send(msg)
    print(f"\n📊 Report sent: {success}")

if __name__ == "__main__":
    analyze()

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
MAX_TRADES_PER_ASSET = 100

# === قائمة العملات (CoinPaprika IDs) ===
COINS = [
    ('btc-bitcoin', 'BTC'),
    ('paxg-pax-gold', 'PAXG'),
    ('zec-zcash', 'ZEC'),
]

# === إعدادات المضاربة السريعة ===
SCALP_RSI_PERIOD = 6
SCALP_BUY_RSI = 30
SCALP_SELL_RSI = 60
SCALP_TAKE_PROFIT_PCT = 1.5
SCALP_TIME_LIMIT_HOURS = 4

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

# ============= CoinPaprika API (مجاني 100% بدون API Key) =============
def get_coinpaprika_ticker(coin_id):
    """جلب السعر الحالي"""
    url = f"https://api.coinpaprika.com/v1/tickers/{coin_id}"
    for attempt in range(3):
        try:
            print(f"  🌐 Requesting {coin_id} ticker (attempt {attempt+1})...")
            response = requests.get(url, timeout=30)
            print(f"  📡 Status: {response.status_code}")
            
            if response.status_code == 429:
                wait_time = 10 * (attempt + 1)
                print(f"  ⏳ Rate limit - waiting {wait_time}s...")
                time.sleep(wait_time)
                continue
            
            response.raise_for_status()
            data = response.json()
            price = data['quotes']['USD']['price']
            print(f"  ✅ Price: ${price:,.2f}")
            return price
        except Exception as e:
            print(f"  ❌ Error: {e}")
            if attempt < 2:
                time.sleep(5)
            else:
                raise
    return None

def get_coinpaprika_ohlcv(coin_id, limit=100):
    """جلب بيانات الشموع (15 دقيقة)"""
    url = f"https://api.coinpaprika.com/v1/ohlcv/{coin_id}"
    params = {"limit": limit, "interval": "15m"}
    
    for attempt in range(3):
        try:
            print(f"  🌐 Requesting {coin_id} OHLCV (attempt {attempt+1})...")
            response = requests.get(url, params=params, timeout=30)
            print(f"  📡 Status: {response.status_code}")
            
            if response.status_code == 429:
                wait_time = 10 * (attempt + 1)
                print(f"  ⏳ Rate limit - waiting {wait_time}s...")
                time.sleep(wait_time)
                continue
            
            response.raise_for_status()
            data = response.json()
            print(f"  ✅ Got {len(data)} candles")
            return data
        except Exception as e:
            print(f"  ❌ Error: {e}")
            if attempt < 2:
                time.sleep(5)
            else:
                raise
    return None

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
    macd = ema_12 - ema_26
    return macd, ema_12, ema_26

def calculate_rsi(prices, period=6):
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

# ============= State Management =============
def load_state():
    if os.path.isfile(STATE_FILE):
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_state(state):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

# ============= Portfolio Management =============
def load_portfolio():
    if os.path.isfile(PORTFOLIO_FILE):
        with open(PORTFOLIO_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    holdings = {}
    avg_buy_price = {}
    last_buy_price = {}
    last_buy_time = {}
    trades_count = {}
    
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

def execute_scalp_trade(coin_name, price, portfolio, rsi):
    trade_action = "لا يوجد تداول"
    current_time = datetime.now()
    
    qty = portfolio['holdings'].get(coin_name, 0.0)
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
        
        if profit_pct >= SCALP_TAKE_PROFIT_PCT:
            should_sell = True
            reason = f"🎯 Take Profit (+{profit_pct:.2f}%)"
        elif rsi > SCALP_SELL_RSI:
            should_sell = True
            reason = f"📈 RSI مرتفع ({rsi:.1f})"
        elif hours_held >= SCALP_TIME_LIMIT_HOURS and profit_pct > 0:
            should_sell = True
            reason = f"⏰ Time Stop ({hours_held:.1f}h)"
            
        if should_sell:
            sell_value = qty * price
            portfolio['cash'] += sell_value
            portfolio['holdings'][coin_name] = 0.0
            portfolio['avg_buy_price'][coin_name] = 0.0
            portfolio['total_trades'] += 1
            trade_action = f"بيع {reason} @ ${price:,.2f} (ربح: ${sell_value - (qty*avg_price):.2f})"
            return trade_action

    if rsi < SCALP_BUY_RSI and portfolio['cash'] >= 50:
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_since = (current_time - last_time).total_seconds() / 3600
            if hours_since < 1:
                return "انتظار (مضاربة سابقة)"

        qty_to_buy = 50 / price
        portfolio['holdings'][coin_name] = qty_to_buy
        portfolio['cash'] -= 50
        portfolio['total_trades'] += 1
        portfolio['trades_count'][coin_name] += 1
        portfolio['avg_buy_price'][coin_name] = price
        portfolio['last_buy_price'][coin_name] = price
        portfolio['last_buy_time'][coin_name] = current_time.isoformat()
        
        trade_action = f"شراء Scalp @ ${price:,.2f} (كمية: {qty_to_buy:.6f})"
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
    print("Running SCALPING BOT with CoinPaprika API...")
    
    last_state = load_state()
    portfolio = load_portfolio()
    coin_reports = []
    current_prices = {}
    new_state = {}
    errors = []
    
    for idx, (coin_id, coin_name) in enumerate(COINS):
        print(f"\n--- {coin_name} ---")
        
        # تأخير بين العملات
        if idx > 0:
            time.sleep(5)
        
        try:
            # جلب السعر الحالي
            price = get_coinpaprika_ticker(coin_id)
            if price is None:
                raise Exception("Failed to get price")
            
            current_prices[coin_name] = price
            
            # جلب بيانات الشموع (100 شمعة، 15 دقيقة)
            ohlcv_data = get_coinpaprika_ohlcv(coin_id, limit=100)
            
            if not ohlcv_data or len(ohlcv_data) == 0:
                raise Exception("No OHLCV data returned")
            
            # استخراج أسعار الإغلاق
            closes = [candle['close'] for candle in ohlcv_data]
            
            # حساب المؤشرات
            rsi = calculate_rsi(closes, SCALP_RSI_PERIOD)
            macd, ema_12, ema_26 = calculate_macd(closes)
            ema_9 = calculate_ema(closes[-20:], 9) if len(closes) >= 20 else None
            ema_21 = calculate_ema(closes[-30:], 21) if len(closes) >= 30 else None
            
            # تنفيذ المضاربة
            trade_action = execute_scalp_trade(coin_name, price, portfolio, rsi)
            
            decision = "HOLD"
            if "شراء" in trade_action: decision = "BUY"
            elif "بيع" in trade_action: decision = "SELL"
            
            coin_reports.append({
                'name': coin_name, 
                'price': price, 
                'rsi': rsi,
                'decision': decision, 
                'trade_action': trade_action,
                'error': None
            })
            
            new_state[coin_name] = {
                'price': price, 'rsi': rsi, 'macd': macd, 'decision': decision
            }
            
            print(f"✅ {coin_name}: ${price:,.2f} | RSI(6): {rsi:.1f} | {trade_action}")
            
        except Exception as e:
            error_msg = str(e)
            print(f"❌ Error processing {coin_name}: {error_msg}")
            errors.append(f"{coin_name}: {error_msg}")
            coin_reports.append({
                'name': coin_name,
                'error': error_msg
            })
    
    save_state(new_state)
    save_portfolio(portfolio)
    
    total_value, total_pnl, pnl_pct = calculate_portfolio_value(portfolio, current_prices)
    
    # بناء الرسالة
    tg = TelegramBot(TELEGRAM_TOKEN, CHAT_ID)
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M UTC')
    
    msg_lines = [f"⚡ <b>Scalping Bot Report (15m)</b>\n{'━' * 25}"]
    
    # عرض بيانات العملات
    for report in coin_reports:
        if report.get('error'):
            msg_lines.append(f"\n⚠️ <b>{report['name']}:</b> خطأ - {report['error'][:60]}")
        else:
            emoji = "🟢" if report['decision'] == "BUY" else ("🔴" if report['decision'] == "SELL" else "🟡")
            msg_lines.append(f"\n{emoji} <b>{report['name']}:</b> ${report['price']:,.2f}")
            msg_lines.append(f"📊 RSI(6): {report['rsi']:.1f}")
            msg_lines.append(f"💼 {report['trade_action']}")
    
    # عرض الأخطاء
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
    msg_lines.append(f"⏰ {timestamp}")
    
    msg = "\n".join(msg_lines)
    success = tg.send(msg)
    print(f"\n📊 Report sent: {success}")

if __name__ == "__main__":
    analyze()

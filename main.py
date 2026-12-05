import requests
import os
import csv
import json
import time
from datetime import datetime, timedelta

# ============= Configuration =============
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = "362387912"
LOG_FILE = "trading_log.csv"
STATE_FILE = "last_state.json"
PORTFOLIO_FILE = "portfolio.json"

VIRTUAL_CASH = 1000.0
MAX_TRADES_PER_ASSET = 100  # نسمح بعدد كبير من الصفقات للـ Scalping

# === قائمة العملات ===
COINS = [
    ('bitcoin', 'BTC'),
    ('pax-gold', 'PAXG'),
    ('zcash', 'ZEC'),
]

# === إعدادات المضاربة السريعة (Scalping) ===
SCALP_RSI_PERIOD = 6          # RSI سريع جداً (6 فترات)
SCALP_BUY_RSI = 30            # شراء عند هبوط حاد
SCALP_SELL_RSI = 60           # بيع عند ارتفاع بسيط (ليس 75)
SCALP_TAKE_PROFIT_PCT = 1.5   # بيع إذا ربحنا 1.5%
SCALP_TIME_LIMIT_HOURS = 4    # بيع إجباري بعد 4 ساعات إذا لم نربح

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

# ============= CoinGecko API (15m Data) =============
def get_coin_market_chart_15m(coin_id, days=1, retries=3):
    """جلب بيانات 15 دقيقة لآخر 24 ساعة"""
    url = f"https://api.coingecko.com/api/v3/coins/{coin_id}/market_chart"
    params = {"vs_currency": "usd", "days": days, "interval": "15m"} # مفتاح الفريم الزمني
    
    for attempt in range(retries):
        try:
            response = requests.get(url, params=params, timeout=30)
            if response.status_code == 429:
                wait_time = 30 * (attempt + 1)
                print(f"⏳ Rate limit - waiting {wait_time}s...")
                time.sleep(wait_time)
                continue
            response.raise_for_status()
            data = response.json()
            return data['prices']
        except Exception as e:
            if attempt < retries - 1:
                time.sleep(15)
            else:
                raise Exception(f"Failed after {retries} attempts: {e}")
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

def calculate_rsi(prices, period=6): # RSI سريع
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
    """منطق المضاربة السريعة"""
    trade_action = "لا يوجد تداول"
    current_time = datetime.now()
    
    # 1. فحص البيع (Take Profit أو Time Stop أو RSI High)
    qty = portfolio['holdings'].get(coin_name, 0.0)
    if qty > 0:
        avg_price = portfolio['avg_buy_price'][coin_name]
        profit_pct = ((price - avg_price) / avg_price) * 100
        
        # وقت الشراء
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        hours_held = 0
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_held = (current_time - last_time).total_seconds() / 3600
        
        # شروط البيع السريع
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

    # 2. فحص الشراء (Scalp Buy)
    if rsi < SCALP_BUY_RSI and portfolio['cash'] >= 50: # نشتري بـ 50$ في كل صفقة
        # تحقق من عدم الشراء المتكرر في نفس الساعة
        last_time_str = portfolio['last_buy_time'].get(coin_name)
        if last_time_str:
            last_time = datetime.fromisoformat(last_time_str)
            hours_since = (current_time - last_time).total_seconds() / 3600
            if hours_since < 1: # ننتظر ساعة على الأقل بين الصفقات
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
    print("Running SCALPING BOT (15m timeframe)...")
    
    last_state = load_state()
    portfolio = load_portfolio()
    alerts = []
    current_prices = {}
    new_state = {}
    
    for idx, (coin_id, coin_name) in enumerate(COINS):
        print(f"\n--- {coin_name} ---")
        
        if idx > 0:
            print(f"⏳ Waiting 30 seconds...")
            time.sleep(30)
        
        try:
            # جلب بيانات 15 دقيقة
            prices_data = get_coin_market_chart_15m(coin_id, days=1)
            
            if not prices_data or len(prices_data) == 0:
                raise Exception("No price data returned")
            
            price = prices_data[-1][1]
            current_prices[coin_name] = price
            closes = [p[1] for p in prices_data]
            
            # حساب المؤشرات السريعة
            rsi = calculate_rsi(closes, SCALP_RSI_PERIOD)
            macd, ema_12, ema_26 = calculate_macd(closes)
            
            # تنفيذ المضاربة
            trade_action = execute_scalp_trade(coin_name, price, portfolio, rsi)
            
            # تسجيل القرار
            last_rsi = last_state.get(coin_name, {}).get('rsi')
            decision = "HOLD"
            if "شراء" in trade_action: decision = "BUY"
            elif "بيع" in trade_action: decision = "SELL"
            
            # تنبيهات
            should_alert = False
            alert_reason = ""
            
            if "شراء" in trade_action or "بيع" in trade_action:
                should_alert = True
                alert_reason = trade_action
            elif abs(price - last_state.get(coin_name, {}).get('price', price)) / price > 0.02: # تغير 2%
                should_alert = True
                alert_reason = "تغير سعر حاد"

            if should_alert:
                alerts.append({
                    'name': coin_name, 'price': price, 'rsi': rsi,
                    'decision': decision, 'trade_action': trade_action,
                    'alert_reason': alert_reason
                })
            
            new_state[coin_name] = {
                'price': price, 'rsi': rsi, 'macd': macd, 'decision': decision
            }
            
            print(f"{coin_name}: ${price:,.2f} | RSI(6): {rsi:.1f} | {trade_action}")
            
        except Exception as e:
            print(f"⚠️ Error processing {coin_name}: {e}")
    
    save_state(new_state)
    save_portfolio(portfolio)
    
    total_value, total_pnl, pnl_pct = calculate_portfolio_value(portfolio, current_prices)
    
    if alerts:
        tg = TelegramBot(TELEGRAM_TOKEN, CHAT_ID)
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M UTC')
        
        msg_lines = [f"⚡ <b>Scalping Bot Alert (15m)</b>\n{'━' * 25}"]
        
        for alert in alerts:
            msg_lines.append(f"\n<b>{alert['name']}:</b> ${alert['price']:,.2f}")
            msg_lines.append(f"📊 RSI(6): {alert['rsi']:.1f}")
            msg_lines.append(f"💼 Trade: {alert['trade_action']}")
            msg_lines.append(f"⚡ Reason: {alert['alert_reason']}")
        
        pnl_emoji = "🟢" if total_pnl >= 0 else "🔴"
        msg_lines.append(f"\n{'━' * 25}")
        msg_lines.append(f"💰 <b>Portfolio:</b> ${total_value:,.2f}")
        msg_lines.append(f"📈 <b>PnL:</b> {pnl_emoji} ${total_pnl:+,.2f} ({pnl_pct:+.2f}%)")
        msg_lines.append(f"🔄 <b>Trades:</b> {portfolio['total_trades']}")
        msg_lines.append(f"⏰ {timestamp}")
        
        msg = "\n".join(msg_lines)
        tg.send(msg)
        print(f"\n🚨 Alert sent")
    else:
        print("\n💤 No scalp opportunity")

if __name__ == "__main__":
    analyze()

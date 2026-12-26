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

# === استراتيجية Smart Grid Pro v2 (بدون فلتر أخبار) ===
TRADE_SIZE = 50
INITIAL_RSI_THRESHOLD = 50
DCA_LEVELS = [-2.0, -5.0, -8.0]
HARD_STOP_LOSS = -10.0
TRAILING_STOP_PCT = 1.5
COOLDOWN_HOURS = 1

# RR ديناميكي
STOP_LOSS_PCT = -4.0
RR_RATIO_TP1 = 2.0
RR_RATIO_TP2 = 3.0
TP1_PCT = abs(STOP_LOSS_PCT) * RR_RATIO_TP1   # +8%
TP2_PCT = abs(STOP_LOSS_PCT) * RR_RATIO_TP2   # +12%

# ============= Telegram Bot =============
class TelegramBot:
    def __init__(self, token, chat_id):
        self.url = f"https://api.telegram.org/bot{token}/sendMessage"
        self.chat_id = chat_id
    
    def send(self, text):
        try:
            resp = requests.post(self.url, json={"chat_id": self.chat_id, "text": text, "parse_mode": "HTML"}, timeout=10)
            if resp.status_code != 200:
                requests.post(self.url, json={"chat_id": self.chat_id, "text": text}, timeout=10)
            return resp.status_code == 200
        except Exception as e:
            print(f"Telegram error: {e}")
            return False

def sanitize(text):
    return str(text).replace('<', '&lt;').replace('>', '&gt;')

# ============= فلتر الويكند لـ BTC فقط =============
def check_weekend_filter(coin_name):
    if coin_name != 'BTC':
        return False, None
    weekday = datetime.utcnow().weekday()
    if weekday == 5:
        return True, "⛔ ويكند (سبت) - فخاخ سيولة BTC"
    if weekday == 6:
        return True, "⛔ ويكند (أحد) - فخاخ سيولة BTC"
    return False, None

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

# ============= Technical Indicators =============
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
            if 'positions' not in portfolio:
                portfolio['positions'] = {}
            return portfolio
    
    holdings, avg_buy_price, last_buy_price = {}, {}, {}
    last_buy_time, trades_count, total_cost, positions = {}, {}, {}, {}
    for _, coin_name in COINS:
        holdings[coin_name] = 0.0
        avg_buy_price[coin_name] = 0.0
        last_buy_price[coin_name] = 0.0
        last_buy_time[coin_name] = None
        trades_count[coin_name] = 0
        total_cost[coin_name] = 0.0
        positions[coin_name] = {'dca_level': 0, 'tp_level': 0, 'highest_profit': 0.0}
    return {
        'cash': VIRTUAL_CASH,
        'holdings': holdings,
        'avg_buy_price': avg_buy_price,
        'last_buy_price': last_buy_price,
        'last_buy_time': last_buy_time,
        'trades_count': trades_count,
        'total_cost': total_cost,
        'positions': positions,
        'total_trades': 0,
        'initial_value': VIRTUAL_CASH,
        'strategy_start_value': VIRTUAL_CASH,
        'strategy_start_date': datetime.now().strftime('%Y-%m-%d'),
        'start_date': datetime.now().strftime('%Y-%m-%d')
    }

def save_portfolio(portfolio):
    with open(PORTFOLIO_FILE, 'w', encoding='utf-8') as f:
        json.dump(portfolio, f, ensure_ascii=False, indent=2)

# ============= Smart Grid Pro v2 Logic =============
def do_buy(coin_name, price, portfolio, label, amount=None):
    buy_amount = amount or TRADE_SIZE
    qty_to_buy = buy_amount / price
    buy_fee = buy_amount * (FEE_PCT / 100)
    total_buy_cost = buy_amount + buy_fee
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

def do_sell(coin_name, price, portfolio, reason, sell_ratio=1.0):
    qty = portfolio['holdings'][coin_name]
    total_cost = portfolio['total_cost'].get(coin_name, 0.0)
    qty_to_sell = qty * sell_ratio
    cost_to_sell = total_cost * sell_ratio
    sell_value = qty_to_sell * price
    sell_fee = sell_value * (FEE_PCT / 100)
    sell_value_after_fee = sell_value - sell_fee
    profit = sell_value_after_fee - cost_to_sell
    portfolio['cash'] += sell_value_after_fee
    portfolio['holdings'][coin_name] = qty - qty_to_sell
    portfolio['total_cost'][coin_name] = total_cost - cost_to_sell
    if sell_ratio >= 1.0:
        portfolio['avg_buy_price'][coin_name] = 0.0
        portfolio['trades_count'][coin_name] = 0
        portfolio['last_buy_price'][coin_name] = 0.0
    portfolio['total_trades'] += 1
    return f"بيع {reason} @ ${price:,.2f} (ربح/خسارة: ${profit:+.2f}, عمولة ${sell_fee:.2f})"

def execute_smart_grid(coin_name, price, portfolio, rsi):
    qty = portfolio['holdings'].get(coin_name, 0.0)
    pos = portfolio['positions'].get(coin_name, {'dca_level': 0, 'tp_level': 0, 'highest_profit': 0.0})
    
    # === فلتر الويكند لـ BTC ===
    is_weekend, weekend_msg = check_weekend_filter(coin_name)
    if is_weekend and qty <= 0:
        return weekend_msg
    
    # === لا يوجد مركز: شراء أولي ذكي ===
    if qty <= 0:
        if rsi < INITIAL_RSI_THRESHOLD and portfolio['cash'] >= (TRADE_SIZE * 1.01):
            pos['dca_level'] = 0
            pos['tp_level'] = 0
            pos['highest_profit'] = 0.0
            portfolio['positions'][coin_name] = pos
            return do_buy(coin_name, price, portfolio, "🟢 دخول أولي")
        if rsi >= INITIAL_RSI_THRESHOLD:
            return f"⏳ انتظار (RSI {rsi:.1f} مرتفع، ننتظر تصحيح)"
        return "لا يوجد تداول (كاش غير كافٍ)"
    
    # === يوجد مركز: منطق الشبكة الذكية مع RR ديناميكي ===
    avg_price = portfolio['avg_buy_price'][coin_name]
    last_price = portfolio['last_buy_price'].get(coin_name, avg_price)
    profit_pct = ((price - avg_price) / avg_price) * 100
    
    if profit_pct > pos.get('highest_profit', 0.0):
        pos['highest_profit'] = profit_pct
        portfolio['positions'][coin_name] = pos
    
    # 1. RR ديناميكي: TP1 = +8% (50%), TP2 = +12% (الباقي)
    if profit_pct >= TP2_PCT and pos['tp_level'] < 2:
        pos['tp_level'] = 2
        portfolio['positions'][coin_name] = pos
        return do_sell(coin_name, price, portfolio, f"🎯 RR نهائي (+{profit_pct:.2f}% = 3x SL)", 1.0)
    elif profit_pct >= TP1_PCT and pos['tp_level'] < 1:
        pos['tp_level'] = 1
        portfolio['positions'][coin_name] = pos
        return do_sell(coin_name, price, portfolio, f"💰 RR جزئي (+{profit_pct:.2f}% = 2x SL)", 0.5)
    
    # 2. Trailing Stop
    trailing_stop = pos['highest_profit'] - TRAILING_STOP_PCT
    if profit_pct < trailing_stop and pos['highest_profit'] > 1.0:
        return do_sell(coin_name, price, portfolio, f"🛡️ Trailing Stop (كان +{pos['highest_profit']:.1f}%, الآن {profit_pct:+.2f}%)", 1.0)
    
    # 3. Stop Loss شامل
    if profit_pct <= HARD_STOP_LOSS:
        return do_sell(coin_name, price, portfolio, f"⚠️ خروج شامل ({profit_pct:.2f}%)", 1.0)
    
    # 4. DCA متدرج
    drop_from_avg = ((price - avg_price) / avg_price) * 100
    dca_level = pos.get('dca_level', 0)
    
    if dca_level < len(DCA_LEVELS):
        next_level = DCA_LEVELS[dca_level]
        if drop_from_avg <= next_level and portfolio['cash'] >= (TRADE_SIZE * 1.01):
            last_time_str = portfolio['last_buy_time'].get(coin_name)
            if last_time_str:
                last_time = datetime.fromisoformat(last_time_str)
                hours_since = (datetime.now() - last_time).total_seconds() / 3600
                if hours_since < COOLDOWN_HOURS:
                    return f"⏳ Cooldown ({hours_since:.1f}h)"
            pos['dca_level'] = dca_level + 1
            portfolio['positions'][coin_name] = pos
            return do_buy(coin_name, price, portfolio, f"📉 DCA Level {pos['dca_level']}/{len(DCA_LEVELS)} ({drop_from_avg:.1f}%)")
    
    return f"🕸️ مراقبة (ربح {profit_pct:+.2f}%, DCA {dca_level}/{len(DCA_LEVELS)}, TP {pos['tp_level']}/2, RR: SL={STOP_LOSS_PCT}% → TP1=+{TP1_PCT:.0f}%, TP2=+{TP2_PCT:.0f}%)"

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
    print("Running SMART GRID PRO v2 (Weekend Filter + RR Dynamic)...")
    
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
            
            trade_action = execute_smart_grid(coin_name, price, portfolio, rsi)
            
            decision = "HOLD"
            if "شراء" in trade_action or "دخول" in trade_action or "DCA" in trade_action: decision = "BUY"
            elif "بيع" in trade_action or "خروج" in trade_action: decision = "SELL"
            elif "⛔" in trade_action: decision = "BLOCKED"
            
            qty = portfolio['holdings'].get(coin_name, 0.0)
            avg_p = portfolio['avg_buy_price'].get(coin_name, 0.0)
            pos = portfolio['positions'].get(coin_name, {})
            if qty > 0:
                profit_now = ((price - avg_p) / avg_p) * 100
                grid_status = f"المركز: {qty:.6f} | المتوسط: ${avg_p:,.2f} | ربح: {profit_now:+.2f}% | DCA: {pos.get('dca_level',0)}/{len(DCA_LEVELS)} | TP: {pos.get('tp_level',0)}/2"
            else:
                grid_status = "لا يوجد مركز"
            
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
    msg_lines = [f"🕸️ <b>Smart Grid Pro v2</b>\n{'━' * 25}"]
    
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
    msg_lines.append(f"🕸️ <b>Strategy:</b> Smart Grid Pro v2 (RR 1:2/1:3, Weekend Filter)")
    msg_lines.append(f"⏰ {timestamp}")
    msg = "\n".join(msg_lines)
    success = tg.send(msg)
    print(f"\n📊 Report sent: {success}")

if __name__ == "__main__":
    analyze()

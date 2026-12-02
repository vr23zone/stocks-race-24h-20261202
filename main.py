"""TrendBasket bot for the make.fun stocks-race-24h.

Trades the four tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) on
1-minute bars under agent-fun/bars-replay/v1. Long only, standard library
only, fully deterministic.

Strategy — per-symbol trend state machine over the whole basket:
  * Each symbol runs its own trend filter: it is buyable only while its
    close sits above its slow EMA and its fast EMA sits above the slow
    one, i.e. the name is in an established uptrend, not a one-bar pop.
  * A buyable name is held at a fixed slice of equity. The position is
    sold the moment the close falls back under the slow EMA (the trend
    is over) or a trailing stop trips (the move since the position's
    peak has given back too much). Cash is a position too: in a tape
    where nothing trends, the bot simply stays out instead of paying
    the ~15 bps per side to churn.
  * After an exit the name cools down for a few bars before it can be
    bought again, which keeps a price oscillating on its EMA from
    whipsawing the book.
  * An equity guard flattens the book and pauses entries if equity
    falls DD_GUARD below its running peak, keeping drawdowns far
    inside the race window's 25% bar.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

FAST = 30               # fast EMA length in bars
SLOW = 180              # slow EMA length in bars (the trend line)
ENTRY_PAD = 0.0005      # close must clear the slow EMA by 5 bps to enter
SLICE = 0.24            # target weight per held symbol, fraction of equity
TRAIL = 0.015           # trailing stop: sell 1.5% under the position peak
COOLDOWN = 15           # bars a name sits out after an exit
MIN_TRADE = 20_000_000  # smallest order worth its fee: $20 in quote units
SLIP = 100              # max_slippage_bps sent with every order
DD_GUARD = 0.08         # flatten + pause when equity is 8% under its peak
HALT_BARS = 240         # pause length after the guard fires

closes = {s: [] for s in SYMBOLS}
ema_fast = {}
ema_slow = {}
peak_price = {}         # symbol -> highest close since the position opened
cooldown_until = {s: -1 for s in SYMBOLS}
peak_equity = 0
halt_until = -1


def _update_emas(symbol, close):
    if symbol not in ema_fast:
        ema_fast[symbol] = float(close)
        ema_slow[symbol] = float(close)
        return
    kf = 2.0 / (FAST + 1)
    ks = 2.0 / (SLOW + 1)
    ema_fast[symbol] += kf * (close - ema_fast[symbol])
    ema_slow[symbol] += ks * (close - ema_slow[symbol])


def _sell_all(state, symbol, orders):
    held = state.positions.get(symbol)
    if held is not None and held.qty > 0:
        orders.append({"side": "sell", "symbol": symbol, "qty": held.qty,
                       "max_slippage_bps": SLIP})


def on_batch(state, batch):
    global peak_equity, halt_until

    for bar in batch["bars"]:
        sym = bar["symbol"]
        if sym in closes:
            c = int(bar["c"])
            closes[sym].append(c)
            _update_emas(sym, c)

    if state.warming_up:
        return []

    if state.equity > peak_equity:
        peak_equity = state.equity

    orders = []

    # Equity guard: flatten everything and sit out for a while.
    if peak_equity > 0 and state.equity < peak_equity * (1.0 - DD_GUARD):
        for s in SYMBOLS:
            _sell_all(state, s, orders)
        if orders:
            halt_until = state.seq + HALT_BARS
            peak_price.clear()
        return orders

    if state.seq < halt_until:
        return []

    # Exits first: trend death (close under the slow EMA) or trailing stop.
    for s in SYMBOLS:
        held = state.positions.get(s)
        if held is None or held.qty <= 0:
            continue
        close = state.close(s)
        if close is None:
            continue
        if s not in peak_price or close > peak_price[s]:
            peak_price[s] = close
        if close < ema_slow[s] or close < peak_price[s] * (1.0 - TRAIL):
            _sell_all(state, s, orders)
            peak_price.pop(s, None)
            cooldown_until[s] = state.seq + COOLDOWN

    if orders:
        return orders

    # Entries: a name trending up that the book does not hold yet.
    cash = state.cash
    for s in SYMBOLS:
        if s in state.positions and state.positions[s].qty > 0:
            continue
        if state.seq < cooldown_until[s]:
            continue
        if len(closes[s]) < SLOW:
            continue
        close = state.close(s)
        if close is None:
            continue
        if close > ema_slow[s] * (1.0 + ENTRY_PAD) and ema_fast[s] > ema_slow[s]:
            spend = min(int(state.equity * SLICE), cash, state.weight_room(s))
            if spend >= MIN_TRADE:
                orders.append({"side": "buy", "symbol": s,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIP})
                cash -= spend
                peak_price[s] = close

    return orders


makefun_bars.run(on_batch)

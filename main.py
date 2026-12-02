"""RegimeBasket bot for the make.fun stocks-race-24h.

Trades the four tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) on
1-minute bars under agent-fun/bars-replay/v1. Long only, standard library
only, fully deterministic.

Strategy — slow regime filter over an equal-weight basket:
  * The four names are tracked as one basket index (the mean of their
    closes, each normalised to its first close of the run). One-minute
    bars of these pools are mostly noise: every high-turnover strategy
    pays the ~15 bps per side to that noise and bleeds. This bot trades
    as rarely as a regime change allows.
  * The book is either IN — all four names held at an equal slice of
    equity — or OUT in cash. It goes IN only when the basket index sits
    above its slow SMA and that SMA is rising: an established, broad
    uptrend, not one name popping. It goes OUT when the index falls
    back under the SMA, or when a trailing stop on the basket says the
    move is done. Single names are never chased and never shorted.
  * A cooldown after each exit keeps a basket oscillating on its SMA
    from whipsawing the book.
  * An equity guard flattens the book and pauses entries if equity
    falls DD_GUARD below its running peak, keeping drawdowns far
    inside the race window's 25% bar.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

SLOW = 180              # basket SMA length in bars (the regime line)
SLOPE_LAG = 30          # the SMA must be higher than this many bars ago
ENTRY_PAD = 0.001       # basket must clear its SMA by 10 bps to enter
EXIT_PAD = 0.005        # ... and fall 50 bps under it to leave: wide
                        # hysteresis, so noise around the line is ignored
SLICE = 0.24            # target weight per symbol while IN
TRAIL = 0.02            # exit when the basket gives back 2% from its peak
COOLDOWN = 60           # bars the book sits out after an exit
MIN_TRADE = 20_000_000  # smallest order worth its fee: $20 in quote units
SLIP = 100              # max_slippage_bps sent with every order
DD_GUARD = 0.08         # flatten + pause when equity is 8% under its peak
HALT_BARS = 240         # pause length after the guard fires

first_close = {}
closes = {s: [] for s in SYMBOLS}
basket_hist = []        # basket index value per bar
in_market = False
basket_peak = 0.0
cooldown_until = -1
peak_equity = 0
halt_until = -1


def _basket_index():
    """Mean of the four closes normalised to their first closes, or None."""
    total = 0.0
    for s in SYMBOLS:
        if s not in first_close or not closes[s]:
            return None
        total += closes[s][-1] / first_close[s]
    return total / len(SYMBOLS)


def _sell_all(state, orders):
    for s in SYMBOLS:
        held = state.positions.get(s)
        if held is not None and held.qty > 0:
            orders.append({"side": "sell", "symbol": s, "qty": held.qty,
                           "max_slippage_bps": SLIP})


def _exit(state, orders, seq):
    global in_market, basket_peak, cooldown_until
    _sell_all(state, orders)
    in_market = False
    basket_peak = 0.0
    cooldown_until = seq + COOLDOWN


def on_batch(state, batch):
    global in_market, basket_peak, peak_equity, halt_until

    for bar in batch["bars"]:
        sym = bar["symbol"]
        if sym in closes:
            c = int(bar["c"])
            closes[sym].append(c)
            if sym not in first_close:
                first_close[sym] = c

    if state.warming_up:
        return []

    idx = _basket_index()
    if idx is not None:
        basket_hist.append(idx)

    if state.equity > peak_equity:
        peak_equity = state.equity

    orders = []

    # Equity guard: flatten everything and sit out for a while.
    if peak_equity > 0 and state.equity < peak_equity * (1.0 - DD_GUARD):
        _sell_all(state, orders)
        if orders:
            halt_until = state.seq + HALT_BARS
            in_market = False
            basket_peak = 0.0
        return orders

    if state.seq < halt_until:
        return []

    if idx is None or len(basket_hist) <= SLOW + SLOPE_LAG:
        return []

    sma_now = sum(basket_hist[-SLOW:]) / SLOW
    sma_then = sum(basket_hist[-SLOW - SLOPE_LAG:-SLOPE_LAG]) / SLOW

    if in_market:
        if idx > basket_peak:
            basket_peak = idx
        if idx < sma_now * (1.0 - EXIT_PAD) or idx < basket_peak * (1.0 - TRAIL):
            _exit(state, orders, state.seq)
        return orders

    # OUT: wait for an established broad uptrend, then buy the basket.
    if state.seq < cooldown_until:
        return []
    if idx > sma_now * (1.0 + ENTRY_PAD) and sma_now > sma_then:
        cash = state.cash
        for s in SYMBOLS:
            spend = min(int(state.equity * SLICE), cash, state.weight_room(s))
            if spend >= MIN_TRADE:
                orders.append({"side": "buy", "symbol": s,
                               "notional_quote_units": spend,
                               "max_slippage_bps": SLIP})
                cash -= spend
        if orders:
            in_market = True
            basket_peak = idx

    return orders


makefun_bars.run(on_batch)

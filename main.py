"""RelativeStrength Rotation bot for the make.fun stocks-race-24h.

Trades the four tokenized US stocks/ETFs (NVDAX, QQQX, SPYX, TSLAX) on
1-minute bars under agent-fun/bars-replay/v1. Long only, standard library
only, fully deterministic.

Strategy — cross-sectional relative-strength rotation:
  * Every REBAL bars, rank the four symbols by their trailing LOOKBACK-bar
    return. Only symbols whose trailing return clears MIN_MOM are eligible
    (a falling name is never bought; cash is a position too).
  * Hold the top TOPK names at fixed target weights (strongest first).
    A no-trade band around each target keeps small drifts from churning
    the book and paying the spread for nothing.
  * Sells and buys never share a reply (a sell's proceeds cannot fund a
    buy in the same batch anyway): on a rebalance bar the bot only trims
    and exits; the freed cash is deployed on the following bars.
  * An equity guard flattens the book and pauses entries if equity falls
    DDBGARD below its running peak, which keeps the race window's
    drawdown bar comfortably out of reach.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

LOOKBACK = 240          # bars of history behind each momentum rank
REBAL = 30              # bars between rebalances
TOPK = 2                # how many names the book holds at once
WEIGHTS = (0.48, 0.38)  # target equity weights, strongest first
MIN_MOM = 0.0010        # trailing return must beat +10 bps to be eligible
BAND = 0.05             # no-trade band, as a fraction of equity
MIN_TRADE = 20_000_000  # smallest order worth its fee: $20 in quote units
SLIP = 100              # max_slippage_bps sent with every order
DD_GUARD = 0.08         # flatten + pause when equity is 8% under its peak
HALT_BARS = 240         # pause length after the guard fires

QUOTE = 1_000_000       # quote units per USDC

closes = {s: [] for s in SYMBOLS}
targets = {}            # symbol -> target value in quote units
last_sell_seq = -10**9
peak_equity = 0
halt_until = -1


def _momentum(symbol):
    """Trailing LOOKBACK-bar return of a symbol, or None without history."""
    hist = closes[symbol]
    if len(hist) <= LOOKBACK:
        return None
    past = hist[-1 - LOOKBACK]
    if past <= 0:
        return None
    return hist[-1] / past - 1.0


def _rebalance(state):
    """Rank the universe and set fresh target values for the top names."""
    global targets
    scored = []
    for s in SYMBOLS:
        m = _momentum(s)
        if m is not None and m > MIN_MOM:
            scored.append((m, s))
    scored.sort(reverse=True)
    targets = {}
    for i, (_m, s) in enumerate(scored[:TOPK]):
        targets[s] = int(state.equity * WEIGHTS[i])


def on_batch(state, batch):
    global last_sell_seq, peak_equity, halt_until

    for bar in batch["bars"]:
        sym = bar["symbol"]
        if sym in closes:
            closes[sym].append(int(bar["c"]))

    if state.warming_up:
        return []

    if state.equity > peak_equity:
        peak_equity = state.equity

    orders = []

    # Equity guard: flatten everything and sit out for a while.
    if peak_equity > 0 and state.equity < peak_equity * (1.0 - DD_GUARD):
        for s, held in state.positions.items():
            if held.qty > 0:
                orders.append({"side": "sell", "symbol": s, "qty": held.qty,
                               "max_slippage_bps": SLIP})
        if orders:
            last_sell_seq = state.seq
            targets.clear()
            halt_until = state.seq + HALT_BARS
        return orders

    if state.seq < halt_until:
        return []

    # Periodic rebalance: refresh targets, then only sell on this bar.
    scored_seq = state.seq - state.warmup_bars
    if scored_seq >= LOOKBACK and scored_seq % REBAL == 0:
        _rebalance(state)

    if not targets and not state.positions:
        return []

    # Sells first: exit names that fell out of the book, trim overweight.
    sold = False
    for s in SYMBOLS:
        held = state.positions.get(s)
        if held is None or held.qty <= 0:
            continue
        value = state.value(s, held.qty)
        want = targets.get(s, 0)
        if want == 0:
            orders.append({"side": "sell", "symbol": s, "qty": held.qty,
                           "max_slippage_bps": SLIP})
            sold = True
        elif value - want > BAND * state.equity and value - want > MIN_TRADE:
            excess = value - want
            qty = held.qty * excess // value
            if qty > 0:
                orders.append({"side": "sell", "symbol": s, "qty": qty,
                               "max_slippage_bps": SLIP})
                sold = True
    if sold:
        last_sell_seq = state.seq
        return orders

    # Buys only on bars where nothing was sold this bar or the bar before,
    # so the cash from a sell has actually settled before it is spent.
    if state.seq - last_sell_seq < 2:
        return orders

    cash = state.cash
    for s in SYMBOLS:
        want = targets.get(s, 0)
        if want <= 0:
            continue
        held = state.positions.get(s)
        value = state.value(s, held.qty) if held else 0
        gap = want - value
        if gap < BAND * state.equity or gap < MIN_TRADE:
            continue
        spend = min(gap, cash, state.weight_room(s))
        if spend < MIN_TRADE:
            continue
        orders.append({"side": "buy", "symbol": s,
                       "notional_quote_units": int(spend),
                       "max_slippage_bps": SLIP})
        cash -= spend

    return orders


makefun_bars.run(on_batch)

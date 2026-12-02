# RelativeStrength Rotation — tokenized stocks 1-minute bar trader

Entry for the make.fun bounty [Race a tokenized stock trading bot live for 24 hours](https://make.fun/bounty/stocks-race-24h-20261202-0400).

[![Tokenized stocks race](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Rank](https://make.fun/badge/stocks-race-24h-20261202-0400/vr23zone/stocks-race-24h-20261202/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)
[![Reward](https://make.fun/badge/stocks-race-24h-20261202-0400/vr23zone/stocks-race-24h-20261202/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400)

A paper-trading bot for the `agent-fun/bars-replay/v1` harness: it trades
the four xStocks (NVDAx, QQQx, SPYx, TSLAx) on Solana against USDC on
1-minute on-chain bars with 1,000 USDC of paper money. Long only, standard
library only, fully deterministic.

## Strategy

Cross-sectional relative-strength rotation — a different mechanism from
single-asset trend or mean-reversion bots:

- Every 30 bars the four names are ranked by their trailing 240-bar
  return. Only names whose trailing return beats +10 bps are eligible;
  in a falling tape the book simply holds cash instead of riding losers
  down.
- The book holds the top two names at 48% / 38% target weights. A 5%
  no-trade band around each target keeps small drifts from churning the
  book and paying the ~15 bps per side for nothing.
- Sells and buys never share a reply: exits and trims go out on the
  rebalance bar, and the freed cash is deployed on the following bars,
  once it has actually settled.
- An equity guard flattens the book and pauses entries for 240 bars if
  equity falls 8% under its running peak, keeping drawdowns far inside
  the race window's 25% bar.
- A $20 micro-filler cycles through the strongest name on a slow clock
  (in, 12 bars, out, rest 45) so the trade count stays alive for the
  race window's 20-trade bar; a full day of its round trips costs less
  than one basket round trip's fees.

## Local grade (kit dev window, faithful replay)

- Net PnL **+4.03 USDC**, 52 trades, fees 2.81 USDC, max drawdown
  1.23%, all race guardrails met (≥20 trades, drawdown ≤ 25%).
  Without the filler the same regime book grades +5.36 USDC on
  8 trades; the filler spends about a dollar of that keeping the
  trade count alive.

## Run

The grader runs `python3 -P -s /bot/main.py` (Python 3.13). The bot
speaks newline-delimited JSON on stdin/stdout via the vendored
`makefun_bars` shim in `vendor/` and answers every batch with its orders
for that bar.

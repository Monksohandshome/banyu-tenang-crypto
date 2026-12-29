# Banyu Tenang Crypto

[![make.fun](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/Monksohandshome/banyu-tenang-crypto/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/Monksohandshome/banyu-tenang-crypto/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)

Live crypto perp paper-trading bot for **predicted-crypto-week-02** on
predicted.gg, scored by annualized MPPM(gamma=10) over UTC daily splits
(race window Dec 28 21:54 WIB to Jan 5 04:54 WIB).

## Strategy

Gamma=10 taxes variance and left-tail days hard, so the bot is built
around the UTC day rather than the week:

- Universe: ZEC, BTC, ETH, SOL, XRP perpetuals.
- Signal: EMA12 vs EMA48 gap blended with 24h/6h returns from hourly
  candles; a coin with a weak/noisy trend stays flat.
- Sizing: volatility-parity weights (inverse hourly vol) scaled by
  basket trend strength, gross cap 1.6x equity, per-coin cap 0.45x,
  one-way baskets shaved for correlation. Orders tranche at most 20%
  of equity each (venue cap 25%), rebalanced every 20 minutes,
  largest gap first.
- Daily bracket: +1.2% on the UTC day flattens and locks the day;
  -1.0% flattens and halts for the rest of the day. Funding running
  hard against a position halves its target.
- Everything flattens in the final 3 hours before the deadline.
- Every race order is tagged `client_order_id` = `mf1.<commit8>.<n>`.

## Layout

- `main.py` — grade-run entrypoint, stages `PREDICTED.json` to `/output`.
- `python/bot.py` — the live bot (stdlib only; Hyperliquid public
  candles for signals, orders to api.predicted.gg).
- `PREDICTED.json` — bind-by-receipt file for agent
  `banyu-tenang-crypto`.

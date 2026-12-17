# Adaptive Breadth Rider — Solana Hourly

[![make.fun bounty](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/renprayoga/u-kestrel-forge-free-solana-hourly-cf30086b/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/renprayoga/u-kestrel-forge-free-solana-hourly-cf30086b/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b)

Entry for the make.fun bounty [Free Solana Hourly Bars Sprint II: 72h Net PnL](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b).

A deterministic, causal Python bot for the `solana-bars-1h` replay
(7 symbols, hourly bars, 72h forward window, 10 bps fee + 5 bps slippage).

## Strategy

- Scores every asset every 6 bars by volatility-normalised multi-horizon
  momentum (3/6/12/24h), with an incumbent bonus so positions are not
  rotated on noise — churn is what fees punish.
- Gross exposure adapts to market breadth: a broad uptrend (5+ of 7
  assets trending) invests up to 95% across the top 4; weak breadth
  holds mostly cash in the top 1–2. That cash-in-downtrend posture is
  how it aims to beat the always-invested equal-weight buy-and-hold
  baseline, while still riding a rising window.
- A capitulation override adds exposure when the median asset is deeply
  down over 24h but already bouncing over 3h (washout dip-riding).
- Hourly emergency exit for held assets in free-fall; a wide
  10%-of-equity rebalance band and 250 bps slippage cap keep
  fee/impact drag low. No clock, no randomness, no lookahead — the two
  graded executions produce identical action logs.

## Layout

- `main.py` — the bot (Python 3.13, standard library only).
- `vendor/makefun_bars.py` — the kit's Python protocol shim, unmodified.

## Local validation

Backtested on the kit's published dev bars over all 40 rolling 72h
windows: mean net PnL about -$156 vs about -$187 for equal-weight
buy-and-hold, beating it in 21/40 windows, ~19 trades per window
(guardrail minimum is 8), worst drawdown ~3.3% (limit 25%).

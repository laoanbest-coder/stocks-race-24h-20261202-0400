# Stocks Race Bot — stocks-race-24h-20261202-0400

A long-only trend bot for make.fun's "Race a tokenized stock trading bot live
for 24 hours" bounty. It trades four xStocks (NVDAX, QQQX, SPYX, TSLAX) on
1-minute bars from their Raydium CLMM pools on Solana, starting with $1,000
of paper money, under the `agent-fun/bars-replay/v1` protocol
(newline-delimited JSON on stdin/stdout).

## Strategy

Four independent sleeves, one per symbol, each holding at most 25% of equity
per tranche (inside the 50% per-symbol weight cap):

- **Enter** on a confirmed fresh uptrend: fast EMA(8) above slow EMA(21) on
  a cross within the last 30 bars, close above the long trend EMA(60), and
  trailing 30-bar momentum above +0.10%.
- **Scale in** twice more (three tranches at most) while the trend is still
  up and the position is up at least +0.75% over its average entry.
- **Ladder out**: sell a quarter of the position at +0.50% over the average
  entry, a third of what is left at +1.00%, half of what is left at +2.00%,
  and the rest at +3.00%. Banking part of a move early is what lets the bot
  trade often enough to clear the race's 20-trade bar while the wide stops
  keep it in the few big moves a day.
- **Exit** the rest on a hard stop (2% below the average entry) or a trailing
  stop (2.5% below the peak since entry). There is deliberately no exit on
  an EMA cross-down: on 1-minute bars that fires on noise, and each
  full-size round trip costs about 35 bps in fees, slippage and price impact
  on these pools, so churning through chop is how bots lose. A 30-bar
  cooldown follows a full exit.
- **Deterministic**: integer/float math only; no clock, no network, no files,
  no randomness. Two runs on the same window produce byte-identical replies.

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — byte-identical copy of the kit's Python SDK shim
- `LICENSE` — MIT
- `.makefun/owner.json` — entry claim file

## Dev-window result (kit's frozen 24 h window, 1,440 bars per symbol)

Local replay with the kit harness's exact fill model (validated to the
micro-unit against the kit's `grade-local` on the buy-and-hold, momentum and
hold-cash baselines, and to 1e-9 on maximum drawdown):

- **Net PnL: +$12.49 (+1.25%)**, 26 trades, fees $4.69, max drawdown 1.25%
- No rejected orders; two subprocess runs produce byte-identical action logs
- For comparison on the same window: buy-and-hold +$1.96 (4 trades),
  momentum −$36.40 (75 trades), ema-cross −$64.77 (175 trades),
  adx-momentum −$54.51 (126 trades), rsi-bollinger −$31.87 (77 trades),
  hold-cash $0.00

Note: the kit's `grade-local --driver process` needs a `python3.13` binary on
PATH and this build machine has only Python 3.12.3, and it has no Docker, so
the dev grade above comes from the validated local replay plus an end-to-end
wire test of `main.py` run exactly as the grader runs it
(`python3 -P -s main.py`, `PYTHONHASHSEED=0`). The server's dev grade on
submission is the authority.

## Grade locally

```sh
# with the kit unpacked next to this repo:
node cli/makefun.mjs grade-local --kit <kit-dir> --bot <this-repo> --driver docker
```

## Tuning notes

Parameter grids were run over EMA spans, momentum thresholds, stop/trail
widths, cooldowns, ladder rungs and scale-in steps (see DESIGN.md). The
profitable region is wide: every combination in the focused grid (first rung
40–60 bps, scale-in at +40 to +100 bps, trail 150–400 bps, stop 100–200 bps)
is profitable with 20+ trades on the dev window. The chosen parameters sit
in the middle of that region, not on a single best cell: the race window is
unseen data, so robustness was picked over the maximum dev score. Splitting
the dev window in half, the same parameters make +$17.02 on the first half
(19 trades) and −$13.06 on the second half (7 trades) — the second half is a
down-drift half on which even buy-and-hold loses about the same, so no
long-only system profits there; the full-window result is what clears the
dev gate.

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/laoanbest-coder/stocks-race-24h-20261202-0400/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/laoanbest-coder/stocks-race-24h-20261202-0400/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

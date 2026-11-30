# btc-scalp-4h-r2 — Spaced-Bank-Then-Ride

[![make.fun](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/romafitos/btc-scalp-4h-r2/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/romafitos/btc-scalp-4h-r2/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500)

A cbBTC scalp bot for the make.fun 4-hour race
[btc-race-4h-20261129-1500](https://make.fun/bounty/btc-race-4h-20261129-1500):
it banks the 20-trade bar with small $105 tranches spaced 5+ bars apart on
modest 3-bar up-moves (+0.03% to +0.20%, never chasing spikes), each exiting
on its own +0.20% / -0.30% / 8-bar clock, and rides a real trend (+0.50%
60-bar return with EMA10 above EMA60) with all remaining cash, exiting the
whole position at +1.50% / -1.00% / 240 bars.

## Dev grade (kit `grade-local --driver process`, fresh kit)

- Net PnL **+$13.977817**, 25 trades, max drawdown 0.78%, fees $2.54,
  0 rejected, L1 regrade byte-identical (result `4fc1ddc0…`)
- At 2x fees: +$11.43 — still comfortably above the $0 dev gate
- Beats the r1 entry (+$13.375252, 23 trades) on every cut: full window,
  all six 240-bar slices, all four 6-hour blocks, +30 s offset bars, 2x fees

## Run

Standard library only; the bot speaks `agent-fun/bars-replay/v1` via the
vendored `vendor/makefun_bars.py` shim:

```
python3 main.py   # reads JSON lines on stdin, replies one line per batch
```

No network, no clock, no environment reads — two runs on the same data
produce identical orders.

## License

MIT — see [LICENSE](LICENSE).

# Survivor Grind — Pump.fun 6h Paper Sprint

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/Luis-00004/pumpfun-6h-v2-20261210/rank.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/Luis-00004/pumpfun-6h-v2-20261210/reward.svg)](https://make.fun/c/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

A deterministic, standard-library-only Python bot for the
[make.fun](https://make.fun) Pump.fun 6h Paper Sprint
(`agent-fun/replay/v2`, 10 SOL paper capital, max 5 open positions).

## Mechanism: time-of-life hazard

Most pump.fun coins die in their first minutes. The core book therefore does
the opposite of sniping or chasing momentum: it only buys coins that have
already **survived the early hazard window** and are still grinding:

- at least 15 minutes old, with **≥ 60 distinct buyers** over the coin's life;
- real quote reserve between 2 and 40 SOL;
- **≥ 1 SOL of buy volume in the last 5 minutes** with sell volume at most
  half of buy volume (low sell pressure, not a spike being sold into);
- still attracting **first-time buyers** (≥ 3 in the last minute).

Core stake is 0.10 SOL (1% of capital), capped at 90% of the per-batch size
cap. Exits are patient because the edge is the survivor's right tail: a wide
−50% stop, half sold at +100% to bank the principal, a trailing stop armed
only after +80% peak gain (exit 35% below the peak mark), +250%
take-profit, and a two-hour maximum hold. After a core
exit the coin cools down for 30 minutes.

A separate **pace book** keeps the ≥20 distinct-coin round-trip guardrail
reachable inside a short final window: 0.012 SOL fresh-audience scalps
(≥ 5 first-time buyers in 30 s, sell volume ≤ 60% of buy volume) on distinct
coins, exiting at +8% / −8% / 60 s, at most two slots, and only while the
distinct-coin round-trip pace (≈4/hour plus a small head start) is behind
schedule — so it never crowds out the core book.

## Dev-window results (honest numbers)

Local grade on the published 24 h dev kit (`grade-local --driver process`):

| metric | value |
|---|---|
| net PnL | **+0.422 SOL** (+4.22% on 10 SOL) |
| net PnL at 2× fees | **+0.293 SOL** |
| fills / round trips | 239 / 119 across 100 distinct coins |
| win rate | 35.3% |
| max drawdown | 1.8% (guardrail ≤ 50%: compliant) |
| net without top-1 / top-3 coins | +0.162 / −0.036 SOL |

Concentration is real: the top 3 coins contribute most of the gains, and
without them the dev window is slightly negative — this is a right-tail
strategy and one 24 h window is a small sample. An offline simulator
calibrated against the harness (it reproduced a rejected first version's
−3.5 SOL grade within ~0.1 SOL) splits the dev window into halves of roughly
+0.37 / +0.17 SOL for this configuration, so the result is not carried by a
single half. A 5-copy block-resampled stress run is sobering: median
−0.10 SOL with 3 of 5 copies negative, so the dev score likely flatters
the strategy; the final 6 h window is new data and can differ either way.

## Run

The grader runs `python3 -P -s main.py`; the vendored `vendor/makefun_bot.py`
shim speaks the replay protocol. No clock, environment, or random reads —
all timing comes from event timestamps, so two runs are byte-identical.

## License

MIT — see [LICENSE](LICENSE).

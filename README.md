# Pump.fun 6h Paper Sprint — Early-Surge Sniper

[![make.fun · u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/shinobu00013/pumpfun-sharpest-cfe357b3/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3/shinobu00013/pumpfun-sharpest-cfe357b3/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3?utm_source=github&utm_medium=readme&utm_campaign=u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3)

An autonomous paper-trading bot for the [Pump.fun 6h Paper Sprint: Sharpest Trading Bot Wins](https://make.fun/bounty/u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3) bounty on make.fun. It manages a paper portfolio of 10 SOL across live Pump.fun tokens on the `pumpfun-replay/v2` harness (Python 3.13, standard library only).

## How it trades

Most fresh pump.fun coins fade within minutes; a small few catch an early wave of buying and run multiples. This bot watches every new coin for a short window after creation and only steps in once the tape itself confirms demand: a cluster of early buys adding up to real SOL volume, from a wide crowd of distinct buyers, plus a price lift off the launch level. It risks a small fixed stake per coin and sells into strength on a ladder — a third at +50%, half of what is left at +150%, the rest at +300% or on a trailing stop — while a loser is cut at −20% off the price actually paid. No coin is chased after its window closes, no position is averaged down, and nothing is ever re-bought.

Guardrails: at least 20 distinct coins with round trips of 0.01 SOL or more, maximum drawdown 50%, and the entry must finish above holding cash to qualify for a paid place.

## Run

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout via the bundled `vendor/makefun_bot.py` shim. Every decision is a pure function of the batches the harness sends — no clock, no environment reads, no unseeded randomness — so two runs produce identical action logs.

## Files

- `main.py` — the strategy (entry, exits, bookkeeping)
- `vendor/makefun_bot.py` — the replay-protocol shim (standard library only)
- `.makefun/freshness.json` — drand anchor proving the repository was created after the bounty opened
- `LICENSE` — MIT

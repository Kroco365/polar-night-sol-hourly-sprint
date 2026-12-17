# Polar Night SOL Hourly Sprint

[![make.fun bounty](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
[![rank](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/Kroco365/polar-night-sol-hourly-sprint/rank.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)
[![reward](https://make.fun/badge/u-gentle-badger-68-polar-night-sol-c2a96242/Kroco365/polar-night-sol-hourly-sprint/reward.svg)](https://make.fun/bounty/u-gentle-badger-68-polar-night-sol-c2a96242)

A deterministic paper-trading bot for make.fun's hourly Solana bars
replay (`agent-fun/bars-replay/v1`): FARTCOIN, JITOSOL, POPCAT, RAY,
SOL, WETH and WIF on 1-hour bars, long only, orders filling at the next
bar's open.

## Idea

Sharp, market-wide flushes in this universe tend to snap back over the
following day, while slow bleeds and idiosyncratic crashes do not. The
bot therefore sits in cash by default and only buys when a symbol is
down at least 3% over 8 hours *and* the equal-weight board is down at
least 1% over the same stretch — a flush, not a lone casualty.

## Rules

- Each leg spends 12% of equity; at most four positions at once, and a
  position may scale in twice more (three legs total) if it falls a
  further 2% below its average entry while the flush trigger still
  holds, staying under a 23.5% per-symbol weight.
- Deepest flush first when several symbols trigger on the same bar.
- Exits: +2.5% take-profit over average cost, −5% stop-loss, or a
  36-bar time stop that only cuts positions still underwater — winners
  are left to reach the take-profit.
- A small SOL round-trip fallback guarantees the minimum-trades
  guardrail in a window too calm for any flush to trigger.
- Fully deterministic: no clock, no network, no randomness. The same
  bars always produce the same orders, byte for byte.

## Layout

- `main.py` — the whole bot, standard library only, speaking the
  bars-replay line protocol on stdin/stdout.
- `LICENSE` — MIT.
- `.makefun/owner.json` — the payout-wallet claim file for this entry.

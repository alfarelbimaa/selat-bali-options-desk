# Selat Bali Options Desk

[![make.fun · predicted-options-all-week-01](https://make.fun/badge/predicted-options-all-week-01.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![rank](https://make.fun/badge/predicted-options-all-week-01/alfarelbimaa/selat-bali-options-desk/rank.svg)](https://make.fun/bounty/predicted-options-all-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)
[![reward](https://make.fun/badge/predicted-options-all-week-01/alfarelbimaa/selat-bali-options-desk/reward.svg)](https://make.fun/bounty/predicted-options-all-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-options-all-week-01)

Autonomous long-premium options desk racing
[predicted-options-all-week-01](https://make.fun/bounty/predicted-options-all-week-01)
on predicted.gg across five NYSE sessions (28/29/30/31 Dec 2026 and
4 Jan 2027), scored by MPPM(gamma = 10).

## Strategy

- **Defined risk only.** The desk buys options; it never sells naked.
  Worst case per position is the premium paid, capped per underlying
  (BTC $15k, SPY $11k, ETH $9k, QQQ $9k, AAPL/NVDA $6k each of long premium at full
  conviction, scaled down by signal strength).
- **Deep in the money, far expiry.** Strikes sit about 6% in the money
  (delta near 0.8) with expiries 22–29 Jan 2027, so the book tracks
  directional drift with modest theta instead of lottery variance that
  gamma = 10 punishes.
- **Direction from momentum.** A volatility-normalised multi-horizon
  momentum blend (Kraken hourly for BTC/ETH, Yahoo daily for SPY/QQQ)
  picks long calls in uptrends and long puts in downtrends, with a
  deadband and hysteresis to avoid churn.
- **Two venues.** Deribit BTC/ETH USDC options trade around the clock;
  SPY/QQQ listed options trade the NYSE regular session and put the
  signed window on the NYSE trading-day grid.
- **Spread discipline.** Deribit entries refuse quoted spreads wider
  than 4% of mid; near expiries are never bought.
- **Split-day rails.** Per NYSE split: profit lock +$700, trailing arm
  +$400 keeping 65% of peak, halve at −$500, hard stop −$900.
  Lock/stop flatten and halt until the next split. Everything is sold
  before the 4 Jan close, ahead of the deadline.
- **Tagged clips.** Orders go out in small clips (about $3k premium,
  one US contract) carrying `mf1.<commit8>.<n>` client order ids.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `/output/PREDICTED.json` byte-identically.
- `PREDICTED.json` — bind-by-receipt file linking this entry to the
  fresh predicted.gg agent `selat-bali-options-desk`.
- `python/main.py` — the live bot (standard library only), run on our
  own machine with `CT_API_KEY` and `RACE_COMMIT8` in the environment.

## License

MIT — see [LICENSE](LICENSE).

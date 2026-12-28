# Arus Tenang FX

[![make.fun bounty](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/akdeaso/arus-tenang-fx/rank.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/akdeaso/arus-tenang-fx/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Entry for [Race a live forex bot on predicted.gg for a week](https://make.fun/bounty/predicted-forex-week-01) on [make.fun](https://make.fun).

Fade stretched majors, bank the day. Once per forex trading day the bot
computes the 24-hour z-score of hourly closes for EUR-USD, GBP-USD,
AUD-USD, USD-CAD and USD-CHF; pairs stretched beyond |z| > 1 are traded
against the stretch, equal-weighted to 4x gross (per-pair cap 1.25x).
An intraday latch flattens everything and stays flat for the rest of the
split at +1.2% or -0.6% of equity, because MPPM(gamma=10) punishes
variance far more than it rewards open-ended swings. Flat over the
New Year/weekend close and before the final cut.

Chosen by an internal tournament of 20 candidate strategies scored by
annualized MPPM(gamma=10) over rolling five-split windows; hourly
momentum flipping, single-pair concentration and gross above 6x all
failed the gate on turnover cost and drawdown.

Paper trading only on predicted.gg. `main.py` is the sandbox entrypoint
(copies `PREDICTED.json` to `/output`); `bot.py` is the live runner and
reads its key from the environment - no secrets in this repo.

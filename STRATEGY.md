# STRATEGY.md — how this bot decides

## The game

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
against BTC on 15-minute candles for 72 hours (288 steps). Every trade
pays a 0.3% fee each way, every trade must be at least 20% of total
holdings, and orders fill at the next candle's open. The score is

    score = final BTC x (1 - worst drawdown)

so a trade has to earn more than its fees *and* more than the drawdown
it causes. A bot that only holds keeps exactly 1 BTC but ranks below
every entry that traded, so at least one filled trade is required.

## The core observation

A 15-minute candle is mostly noise. The assets move roughly 0.2-0.3%
per 15 minutes in either direction, while a real 72-hour trend is only
a few percent. That means no short-horizon signal can separate a trend
from noise: every threshold that fires in a trend also fires in chop,
and every round trip costs 0.6% of the position in fees. The practice
window (1-4 Dec 2026) showed the other side of the same coin: BTC
crashed ~14% in dollars while ETH gained ~9% and SOL ~10% against BTC,
so the entries that placed were the ones that rode that late, fast
alts-vs-BTC rally and held it.

The strategy follows from that: **trade rarely, and then hold.**
One trend trade per asset per window at most, entered only on a move
large enough that it is unlikely to be noise, and exited only on a real
reversal, a wide stop, or a trailing stop after a big gain. In chop the
bot mostly sits in BTC; in a real trend it is invested.

## How it decides, line by line

The bot keeps its own ledger that mirrors the house engine exactly:
BTC balance, positions, pending orders, latest closes, and total
holdings E (balance + positions at latest close). A pending buy is
checked against the balance less other pending buys, exactly as the
house rejects it; a pending order fills at the next candle's open for
its asset, or never fills if that asset has no candle at the next step.
All amounts are integers in pBTC.

Per asset it tracks the closes, a 4-hour EMA (16 steps), a 12-hour EMA
(48 steps), and the open leg (entry price, peak price, entry step).

**Warm-up (steps 0-47):** hold. The 12-hour EMA is meaningless before
that.

**Global brake:** if total holdings fall 5% below their running peak,
sell every position. Once flat, the peak is re-baselined to current
holdings, so the brake is a circuit breaker, not a permanent halt.

**Trend entry (one per asset per window, 30% of holdings):** all of
these must hold for 16 straight steps (4 hours), so a one-candle spike
that reverts at once never triggers an entry:

- 48-step momentum >= +1.5% (the asset rose 1.5% over 12 hours)
- close >= +1.0% above the 12-hour EMA
- 4-hour EMA at or above the 12-hour EMA

**Trend exit (sell 100%, i.e. close the whole position):**

- the close falls 3.0% below the 12-hour EMA (real reversal), or
- the position falls 6.0% below its entry (wide stop loss), or
- the position gained 8% and then falls 3.0% below its peak
  (trailing stop), or
- 288 steps pass (never happens inside the window).

After an exit the asset is not re-entered for 16 steps.

**No new buys in the last 16 steps** (an order on the last step never
fills, and a late trade pays two fees for almost no time in the market).

**Fallback (prize eligibility):** if nothing has traded by step 240,
buy 20% of the best 2-hour momentum above +0.2%; if still nothing by
step 265, buy 20% of the best momentum whatever it is. One fallback
trade at most. This guarantees the one filled trade an entry needs,
at a worst-case cost of about 0.1-0.2% of holdings.

## What it deliberately does not do

- No dip-buying, no mean reversion, no scalping: at 15-minute scale
  with a 0.6% round-trip fee those legs churned away the edge in every
  local test.
- No shorting (the harness does not offer it): in a downtrend the bot
  is simply in BTC.
- No machine learning, no external data, no network, no randomness.
  The bot is fully deterministic: two runs on the same candles give
  byte-identical decisions.

## Local testing

Tested locally against a faithful replica of the house engine
(`sim.py` in the build notes, not shipped) on synthetic 15-minute
candles: trending, falling, choppy, mixed, crash-and-recovery,
rally-and-crash, flat, volatile-chop and single-asset-moon regimes,
plus a regime-switching generator with persistent multi-hour trends
and a late-rally scenario modelled on the real 1-4 Dec 2026 practice
window (flat, then alts rally ~10% vs BTC). Typical results: 1-3
filled trades per 72-hour window, worst drawdowns mostly under 1.5%,
scores from ~0.95 in the worst synthetic chop to ~1.07 when a real
trend is caught. Robustness: byte-identical decisions across two
runs, valid JSON answers to malformed lines, clean exit on empty
input, correct expiry of orders when an asset's candle is missing,
and a full 864-line run in ~0.05 s.

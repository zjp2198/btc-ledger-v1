#!/usr/bin/env python3
"""BTC Ledger trend bot for make.fun (harness btc-ledger/v1).

Reads JSON candle lines from stdin, one per asset per 15-minute step in the
order ETH, SOL, RAY, and answers each line with exactly one JSON decision
before the next line arrives:

    {"action": "hold"}
    {"action": "buy", "pct": N}
    {"action": "sell", "pct": N}          (N is a whole number, 20..100)

Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit of
the asset.  Orders fill at the next candle's open and pay a 0.3% fee.
Score = final BTC x (1 - worst drawdown), so this bot is built to preserve
capital first and only trade confirmed trends: it sits in BTC most of the
time, takes at most one trend trade per asset per window, enters only on
a move large enough that it is unlikely to be noise -- a 12-hour rise
over 1.5% with the close riding above its 12-hour EMA, holding for four
straight hours before entry -- and then holds it until a real reversal,
a wide stop, or a trailing stop after a big gain.

Why so reluctant: 15-minute candles are mostly noise (about 0.4% per
step) while a real 72-hour trend is only a few percent, so no
short-horizon signal can separate a trend from noise -- every threshold
that fires in a trend also fires in chop, and every round trip costs
0.6% of the position in fees.  The answer is to trade rarely and then
hold.  A single small fallback trade guarantees the one filled trade an
entry needs to be prize-eligible.

Stdlib only.  Fully deterministic: no randomness, no clock, no network,
no environment input.  Two runs on the same candles give identical
decisions.
"""

import json
import sys

ASSETS = ("ETH", "SOL", "RAY")
STEP_MS = 900000  # 15 minutes between step closes

START_PBTC = 1_000_000_000_000
SCALE = 1_000_000_000_000  # pBTC per BTC, and 10^-12 units per asset unit
FEE_NUM = 9970             # keep 99.7% after the 0.3% fee
FEE_DEN = 10000

# --- Strategy parameters (all in basis points unless noted) ---------------
FAST_SPAN = 16             # fast EMA: 4 hours (weak confirmation only)
SLOW_SPAN = 48             # slow EMA: 12 hours (the trend line)
WARMUP_STEPS = 48          # no trading until the slow EMA is meaningful
TREND_BUY_PCT = 30         # % of total holdings per trend entry
FALLBACK_PCT = 20          # % of total holdings for the fallback trade
MOM_LOOKBACK = 48          # steps of the momentum that gates an entry
ENTER_MOM_BPS = 150        # momentum over the lookback must beat +1.5%
ENTER_RATIO_BPS = 100      # close must sit >= +1.0% above the slow EMA
ENTER_GAP_BPS = 0          # ...with the fast EMA at or above the slow EMA
CONFIRM_STEPS = 16         # entry signal must hold for 16 straight steps
EXIT_RATIO_BPS = -300      # exit when the close falls 3.0% below slow EMA
TREND_STOP_BPS = -800      # trend leg stops out at -8.0% from entry
TREND_TRAIL_BPS = -300     # ...or 3.0% below its peak once it gained +8%
TREND_TRAIL_ARM_BPS = 800
TREND_MAX_AGE = 288        # trend leg has no time limit inside the window
REENTRY_COOLDOWN = 16      # steps to wait before re-entering after an exit
GLOBAL_DD_BPS = -500       # -5% from peak equity: exit every position
NO_BUY_AFTER_STEP = 272    # no new buys in the last 4 hours (16 steps)
FALLBACK_STEP = 240        # if nothing has traded yet, take a small trade
FALLBACK_MOM_BPS = 20      # ...on the best 2-hour momentum above +0.2%
LAST_CHANCE_STEP = 265     # ...or, failing that, on the best momentum at all


def bps(numerator, denominator):
    """(numerator / denominator - 1) in basis points, integer math."""
    if denominator <= 0:
        return None
    return (numerator * 10000) // denominator - 10000


class Ledger:
    """Mirrors the house engine's account, exactly as the rules state it.

    balance: BTC balance in pBTC.  positions: asset -> qty in 10^-12 units.
    pending: asset -> order decided but not yet filled.  An order fills at
    the next candle's open for its asset; if that asset has no candle at
    the next step, the order never fills.
    """

    def __init__(self):
        self.balance = START_PBTC
        self.positions = {a: 0 for a in ASSETS}
        self.pending = {a: None for a in ASSETS}
        self.latest_close = {a: None for a in ASSETS}
        self.filled_trades = 0
        self.orders_issued = 0

    def total_holdings(self):
        total = self.balance
        for a in ASSETS:
            qty = self.positions[a]
            close = self.latest_close[a]
            if qty > 0 and close:
                total += (qty * close) // SCALE
        return total

    def pending_buy_spend(self):
        spend = 0
        for a in ASSETS:
            order = self.pending[a]
            if order is not None and order["side"] == "buy":
                spend += order["spend"]
        return spend

    def apply_fill(self, asset, line_t, line_open):
        """Fill (or expire) this asset's pending order at this line's open."""
        order = self.pending[asset]
        if order is None:
            return None
        if line_t > order["t"] + STEP_MS:
            # The asset had no candle at the next step: the order never
            # fills and is simply gone.
            self.pending[asset] = None
            return None
        if line_t < order["t"] + STEP_MS:
            return None  # not the fill step yet (cannot happen in order)
        self.pending[asset] = None
        if line_open <= 0:
            return None
        if order["side"] == "buy":
            qty = ((order["spend"] * FEE_NUM // FEE_DEN) * SCALE) // line_open
            if qty <= 0:
                return None  # rejected at the fill, takes no BTC
            self.balance -= order["spend"]
            self.positions[asset] += qty
            self.filled_trades += 1
            return {"kind": order["kind"], "qty": qty,
                    "entry": line_open, "peak": line_open}
        # sell
        qty = order["qty"]
        if qty <= 0:
            return None
        qty = min(qty, self.positions[asset])
        if qty <= 0:
            return None
        proceeds = ((qty * line_open) // SCALE) * FEE_NUM // FEE_DEN
        self.balance += proceeds
        self.positions[asset] -= qty
        self.filled_trades += 1
        return {"filled": True}

    def decide_buy(self, asset, pct, kind, line_t):
        """Issue a buy if the spend fits the balance; else None."""
        total = self.total_holdings()
        spend = (total * pct) // 100
        if spend <= 0:
            return None
        if spend > self.balance - self.pending_buy_spend():
            return None
        self.pending[asset] = {"side": "buy", "spend": spend,
                               "kind": kind, "t": line_t}
        self.orders_issued += 1
        return {"action": "buy", "pct": pct}

    def decide_sell(self, asset, line_t):
        """Sell the whole position (pct 100 always closes it); else None."""
        qty = self.positions[asset]
        close = self.latest_close[asset]
        if qty <= 0 or not close:
            return None
        total = self.total_holdings()
        # pct 100 asks for E worth of the asset: always >= the position,
        # so the house sells the whole position.
        amount = (total * SCALE) // close
        sell_qty = qty if amount >= qty else amount
        if sell_qty <= 0:
            return None
        self.pending[asset] = {"side": "sell", "qty": sell_qty, "t": line_t}
        self.orders_issued += 1
        return {"action": "sell", "pct": 100}


class AssetState:
    """Price history, indicators and the open leg for one asset."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.leg = None  # {"kind","entry","peak","step"}
        self.cooldown_until = -1  # no re-entry before this step
        self.signal_run = 0  # consecutive steps the entry signal held

    def update(self, close):
        self.closes.append(close)
        alpha_fast = 2.0 / (FAST_SPAN + 1)
        alpha_slow = 2.0 / (SLOW_SPAN + 1)
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
        else:
            self.ema_fast += alpha_fast * (close - self.ema_fast)
            self.ema_slow += alpha_slow * (close - self.ema_slow)
        if self.leg is not None and close > self.leg["peak"]:
            self.leg["peak"] = close

    def change_bps(self, steps_back):
        if len(self.closes) <= steps_back:
            return None
        now = self.closes[-1]
        then = self.closes[-1 - steps_back]
        return bps(now, then)

    def ema_gap_bps(self):
        if self.ema_fast is None or self.ema_slow is None \
                or self.ema_slow <= 0:
            return None
        return int((self.ema_fast / self.ema_slow - 1.0) * 10000)

    def slow_ratio_bps(self):
        """Latest close against the slow EMA, in bps."""
        if self.ema_slow is None or self.ema_slow <= 0 \
                or not self.closes:
            return None
        return int((self.closes[-1] / self.ema_slow - 1.0) * 10000)


class Bot:
    def __init__(self):
        self.ledger = Ledger()
        self.assets = {a: AssetState() for a in ASSETS}
        self.t0 = None
        self.step_idx = 0
        self.peak_equity = START_PBTC
        self.brake = False  # set on a 5% drawdown; blocks new buys
        self.fallback_done = False  # one fallback trade at most
        self.trend_entered = set()  # assets that already had a trend leg

    def step_of(self, t):
        if self.t0 is None:
            self.t0 = t
        return (t - self.t0) // STEP_MS

    def handle(self, line):
        """Return the decision dict for one input line."""
        hold = {"action": "hold"}
        try:
            msg = json.loads(line)
            asset = msg["asset"]
            t = int(msg["t"])
            open_p = int(msg["open"])
            close_p = int(msg["close"])
        except (ValueError, KeyError, TypeError):
            return hold
        if asset not in ASSETS or t < 0 or open_p <= 0 or close_p <= 0:
            return hold

        self.step_idx = self.step_of(t)
        state = self.assets[asset]
        ledger = self.ledger

        # 1) Fills for this asset land before this line is answered.
        filled = ledger.apply_fill(asset, t, open_p)
        if filled is not None and "kind" in filled:
            state.leg = {"kind": filled["kind"], "entry": filled["entry"],
                         "peak": filled["peak"], "step": self.step_idx}
        elif filled is not None:
            state.leg = None  # a sell filled: the leg is closed

        # 2) Record the candle and the latest close.
        ledger.latest_close[asset] = close_p
        state.update(close_p)

        if self.step_idx < WARMUP_STEPS:
            return hold

        # 3) Equity peak and the global drawdown brake.
        equity = ledger.total_holdings()
        if equity > self.peak_equity:
            self.peak_equity = equity
        if equity * 10000 <= self.peak_equity * (10000 + GLOBAL_DD_BPS):
            self.brake = True
        if self.brake:
            if ledger.positions[asset] > 0:
                decision = ledger.decide_sell(asset, t)
                if decision is not None:
                    return decision
            if all(ledger.positions[a] == 0 for a in ASSETS):
                # Bank the drawdown and re-baseline the peak: the brake
                # is a circuit breaker, not a permanent halt.  Without
                # this the bot could never trade again after one dip,
                # because equity stays below 95% of the old peak forever.
                self.brake = False
                self.peak_equity = equity
            return hold

        # 4) Exits for the open leg on this asset.
        leg = state.leg
        if leg is not None and ledger.positions[asset] > 0:
            close = close_p
            entry = leg["entry"]
            age = self.step_idx - leg["step"]
            exit_now = False
            if state.slow_ratio_bps() is not None \
                    and state.slow_ratio_bps() <= EXIT_RATIO_BPS:
                exit_now = True  # close fell well below the trend line
            elif bps(close, entry) is not None \
                    and bps(close, entry) <= TREND_STOP_BPS:
                exit_now = True  # wide stop loss
            elif bps(state.leg["peak"], entry) is not None \
                    and bps(state.leg["peak"], entry) \
                    >= TREND_TRAIL_ARM_BPS \
                    and bps(close, state.leg["peak"]) is not None \
                    and bps(close, state.leg["peak"]) \
                    <= TREND_TRAIL_BPS:
                exit_now = True  # trailing stop after a big gain
            elif age >= TREND_MAX_AGE:
                exit_now = True
            if exit_now:
                decision = ledger.decide_sell(asset, t)
                if decision is not None:
                    # Do not jump straight back in: the exit signal
                    # usually still holds on the next line.
                    state.cooldown_until = self.step_idx + REENTRY_COOLDOWN
                    return decision

        # 5) Entries: one trend leg per asset per window, never while a
        # leg is open.
        if ledger.positions[asset] > 0 or ledger.pending[asset] is not None:
            return hold
        if self.step_idx >= NO_BUY_AFTER_STEP:
            return hold
        if self.step_idx < state.cooldown_until:
            return hold

        mom = state.change_bps(MOM_LOOKBACK)
        gap = state.ema_gap_bps()
        ratio = state.slow_ratio_bps()

        # Trend entry: a large move over the lookback, the close riding
        # clearly above its 12-hour EMA, fast EMA confirming -- and the
        # signal must have held for CONFIRM_STEPS straight steps, so a
        # one-candle spike that reverts at once never triggers an entry.
        # One shot per asset: no whipsaw re-entries.
        signal = asset not in self.trend_entered \
            and ratio is not None and gap is not None \
            and mom is not None \
            and mom >= ENTER_MOM_BPS \
            and ratio >= ENTER_RATIO_BPS \
            and gap >= ENTER_GAP_BPS
        if signal:
            state.signal_run += 1
        else:
            state.signal_run = 0
        if signal and state.signal_run >= CONFIRM_STEPS:
            decision = ledger.decide_buy(asset, TREND_BUY_PCT, "trend", t)
            if decision is not None:
                self.trend_entered.add(asset)
                state.signal_run = 0
                return decision

        # Fallback: an entry needs at least one filled trade to be
        # prize-eligible, so if nothing has traded by step 240, take a
        # small trade on the best 2-hour momentum above +0.2%.  The gate
        # is on filled trades (not orders issued), so a rejected fill
        # still gets a second chance; one fallback trade at most.
        if not self.fallback_done and ledger.filled_trades == 0 \
                and ledger.pending_buy_spend() == 0:
            mom8 = state.change_bps(8)
            if self.step_idx >= FALLBACK_STEP:
                best = self._best_momentum_asset()
                if best == asset and mom8 is not None \
                        and mom8 >= FALLBACK_MOM_BPS:
                    decision = ledger.decide_buy(asset, FALLBACK_PCT,
                                                 "fallback", t)
                    if decision is not None:
                        self.fallback_done = True
                        return decision
            if self.step_idx >= LAST_CHANCE_STEP:
                best = self._best_momentum_asset()
                if best == asset:
                    decision = ledger.decide_buy(asset, FALLBACK_PCT,
                                                 "fallback", t)
                    if decision is not None:
                        self.fallback_done = True
                        return decision

        return hold

    def _best_momentum_asset(self):
        """Asset with the highest 8-step momentum among tradeable ones."""
        best = None
        best_mom = None
        for asset in ASSETS:
            state = self.assets[asset]
            if self.ledger.positions[asset] > 0 \
                    or self.ledger.pending[asset] is not None:
                continue
            if self.step_idx < state.cooldown_until:
                continue
            mom = state.change_bps(8)
            if mom is None:
                continue
            if best_mom is None or mom > best_mom:
                best_mom = mom
                best = asset
        return best


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        if not line.strip():
            continue
        decision = bot.handle(line)
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())

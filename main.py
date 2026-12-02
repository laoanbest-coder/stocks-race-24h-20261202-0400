"""Stocks trend bot for make.fun stocks-race-24h-20261202-0400 (agent-fun/bars-replay/v1).

Four independent trend sleeves, one per xStock (NVDAX, QQQX, SPYX, TSLAX), on
1-minute bars, $1,000 paper money. Each sleeve buys on a confirmed fresh
uptrend (fast EMA above slow EMA on a recent cross, close above the long trend
EMA, trailing 30-bar momentum positive), then manages the position as
tranches with a ladder of partial exits:

- Scale-in: while the trend is still up and the position is up at least
  add_bps over its average entry, buy another tranche (at most max_tranches
  of weight_bps of equity each, inside the 50% per-symbol weight cap).
- Ladder: sell a fraction of the position at +50 bps over the average entry,
  a third of what is left at +100, half of what is left at +200, and the
  rest at +300. Banking part of a move early is what lets the bot trade
  often enough to clear the race's 20-trade bar while the wide stops keep
  it in the few big moves a day.
- Stops: the rest of a position exits on a 2% hard stop under its average
  entry or a 2.5% trailing stop under its peak since entry. There is
  deliberately no exit on an EMA cross-down: on 1-minute bars that fires on
  noise, and each full-size round trip costs about 35 bps in fees, slippage
  and price impact on these pools, so churning through chop is how bots
  lose. A 30-bar cooldown follows a full exit.

Deterministic: integer/float math only; no clock, no network, no files, no
randomness. Two runs on the same window produce byte-identical replies.

Strategy parameters live in PARAMS below; the replay harness in the kit grades
it on the frozen 24 h dev window before it can race.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOLS = ("NVDAX", "QQQX", "SPYX", "TSLAX")

# Strategy parameters (tuned on the dev window; see DESIGN.md for the grids).
# Chosen from the middle of a wide good region, not the single best cell:
# entry on a fresh EMA(8/21) cross + close above EMA(60) + 30-bar momentum
# above 0.10%; scale in twice more at +75 bps while the trend holds; ladder
# out at +50/+100/+200/+300 bps; 2% hard stop, 2.5% trailing stop. Every
# nearby combination in the grid (first rung 40-60 bps, add 40-100, trail
# 150-400, stop 100-200) is also profitable with 20+ trades on the dev
# window, so the result is not a knife-edge fit.
PARAMS = {
    "fast_span": 8,         # fast EMA span (bars)
    "slow_span": 21,        # slow EMA span (bars)
    "long_span": 60,        # long trend EMA span (bars)
    "mom_lookback": 30,     # trailing momentum lookback (bars)
    "mom_min_bps": 10,      # min trailing momentum to enter (bps)
    "cross_fresh_bars": 30, # enter only if the fast/slow cross happened this recently
    "stop_bps": 200,        # hard stop below the average entry fill price (bps)
    "trail_bps": 250,       # trailing stop below the peak since entry (bps)
    "cooldown_bars": 30,    # bars after a full exit during which no new entry is taken
    "weight_bps": 2500,     # equity share bought per tranche (bps)
    "max_tranches": 3,      # tranches per position at most
    "add_bps": 75,          # scale in when the position is up this far (bps)
    "rungs": ((50, 2500), (100, 3333), (200, 5000), (300, 10000)),
    # ladder rungs: (gain over average entry in bps, fraction of the current
    # quantity sold in bps); the last rung sells everything left.
    "max_slippage_bps": 100,  # 1% past the latest close, either side
}


class Ema:
    """One EMA over closes: seeded as the mean of its first span, then the usual
    2 / (span + 1) recursion. Float64, same arithmetic every run."""

    def __init__(self, span):
        self.span = span
        self.warm = []
        self.value = None

    def push(self, close):
        if self.value is not None:
            self.value += (2.0 / (self.span + 1)) * (close - self.value)
            return
        self.warm.append(close)
        if len(self.warm) == self.span:
            self.value = sum(self.warm) / self.span

    @property
    def ready(self):
        return self.value is not None


class Sleeve:
    """One symbol's trend state: EMAs, close history, and its position's bookkeeping
    (rebuilt from the fills, so the average entry price is exact)."""

    def __init__(self, params):
        self.p = params
        self.fast = Ema(params["fast_span"])
        self.slow = Ema(params["slow_span"])
        self.long = Ema(params["long_span"])
        self.closes = []          # closes (int, price_scale units) in bar order
        self.prev_gap = None      # fast - slow after the previous bar
        self.cross_bar = None     # index of the latest fast-above-slow cross
        self.bars_since_exit = 10 ** 9  # bars since the last full sell
        self.qty = 0              # quantity held (raw units)
        self.entry_px = None      # quantity-weighted average entry fill price
        self.peak = None          # highest close since entry
        self.tranches = 0         # tranches bought into the open position
        self.ladder = 0           # ladder rungs already sold

    def on_close(self, close):
        """Fold one bar's close in."""
        self.closes.append(close)
        self.bars_since_exit += 1
        self.fast.push(close)
        self.slow.push(close)
        self.long.push(close)
        if self.fast.ready and self.slow.ready:
            gap = self.fast.value - self.slow.value
            if self.prev_gap is not None and gap > 0 and self.prev_gap <= 0:
                self.cross_bar = len(self.closes) - 1
            self.prev_gap = gap

    def on_fill(self, fill):
        """Fold one filled order in: buys add a tranche (or open the position),
        sells shrink it; a full sell resets the position bookkeeping."""
        if fill["side"] == "buy":
            px = int(fill["price"])
            q = int(fill["qty"])
            if self.qty == 0:
                self.entry_px = px
                self.peak = px
                self.tranches = 0
                self.ladder = 0
            else:
                self.entry_px = (self.entry_px * self.qty + px * q) // (self.qty + q)
            self.qty += q
            self.tranches += 1
        else:
            q = int(fill["qty"])
            self.qty -= q
            if self.qty == 0:
                self.entry_px = None
                self.peak = None
                self.tranches = 0
                self.ladder = 0
                self.bars_since_exit = 0

    def momentum_bps(self):
        """Trailing return over mom_lookback bars, in bps (integer math)."""
        n = self.p["mom_lookback"]
        if len(self.closes) <= n:
            return None
        then = self.closes[-1 - n]
        now = self.closes[-1]
        if then <= 0:
            return None
        return (now - then) * 10000 // then

    def trend_up(self):
        """True when the trend filters all point up on the latest close: a
        fresh fast/slow cross, close above the long EMA, momentum positive."""
        if self.bars_since_exit < self.p["cooldown_bars"]:
            return False
        if not (self.fast.ready and self.slow.ready and self.long.ready):
            return False
        if self.fast.value <= self.slow.value:
            return False
        if self.closes[-1] <= self.long.value:
            return False
        mom = self.momentum_bps()
        if mom is None or mom < self.p["mom_min_bps"]:
            return False
        if self.cross_bar is None:
            return False
        age = (len(self.closes) - 1) - self.cross_bar
        if age > self.p["cross_fresh_bars"]:
            return False
        return True

    def trend_still_up(self):
        """True when the trend is still up (for scale-ins): no fresh-cross
        requirement, just fast above slow, close above the long EMA and
        momentum still positive."""
        if not (self.fast.ready and self.slow.ready and self.long.ready):
            return False
        if self.fast.value <= self.slow.value:
            return False
        if self.closes[-1] <= self.long.value:
            return False
        mom = self.momentum_bps()
        return mom is not None and mom > 0

    def gain_bps(self, close):
        """The open position's gain over its average entry, in bps."""
        if self.entry_px is None:
            return 0
        return (close - self.entry_px) * 10000 // self.entry_px

    def stop_hit(self, close):
        """True when the hard stop or the trailing stop fires at this close."""
        if self.entry_px is not None and \
                close * 10000 <= self.entry_px * (10000 - self.p["stop_bps"]):
            return True
        if self.peak is not None and \
                close * 10000 <= self.peak * (10000 - self.p["trail_bps"]):
            return True
        return False


class Bot:
    """Per-run strategy state: one sleeve per symbol."""

    def __init__(self, params):
        self.p = params
        self.sleeves = {s: Sleeve(params) for s in SYMBOLS}


BOT = Bot(PARAMS)


def reset_bot(params=None):
    """Fresh strategy state (used by the local replay harness to grid-search
    parameters; the graded runs always use the module-level PARAMS)."""
    global BOT
    BOT = Bot(params if params is not None else PARAMS)
    return BOT


def on_batch(state, batch):
    """Decide this batch's orders. One reply per batch; sells first, then buys
    (a sell's proceeds never fund a buy of the same reply). Orders decided here
    fill at the next bar's open."""
    # Fold in this batch's fills first: a filled buy sets the position's cost
    # basis (its fill price); a filled sell clears it and starts the cooldown.
    # A rejected order changes nothing, so its trigger is still live on the
    # next bar and is simply sent again.
    for f in batch["fills"]:
        if f["symbol"] not in SYMBOLS or f["status"] != "filled":
            continue
        BOT.sleeves[f["symbol"]].on_fill(f)
    if state.warming_up:
        return []  # warm-up bars seed history; orders on them would be rejected
    orders = []
    cash_left = state.cash
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    for bar in batch["bars"]:
        sym = bar["symbol"]
        if sym not in SYMBOLS:
            continue
        sleeve = BOT.sleeves[sym]
        close = int(bar["c"])
        sleeve.on_close(close)
        held = state.positions.get(sym)
        if held is not None and sleeve.qty > 0:
            # Track the peak since entry for the trailing stop.
            if sleeve.peak is None or close > sleeve.peak:
                sleeve.peak = close
            acted = False
            # Ladder: sell a fraction at each rung as the gain reaches it.
            if sleeve.ladder < len(BOT.p["rungs"]):
                take, frac = BOT.p["rungs"][sleeve.ladder]
                if sleeve.gain_bps(close) >= take:
                    last = sleeve.ladder == len(BOT.p["rungs"]) - 1
                    q = sleeve.qty if last else sleeve.qty * frac // 10000
                    if q > 0 and (last or q < sleeve.qty):
                        orders.append({
                            "side": "sell",
                            "symbol": sym,
                            "qty": q,
                            "max_slippage_bps": BOT.p["max_slippage_bps"],
                        })
                        sleeve.ladder += 1
                        acted = True
            # Stops: the rest exits whole on a hard or trailing stop.
            if not acted and sleeve.stop_hit(close):
                orders.append({
                    "side": "sell",
                    "symbol": sym,
                    "qty": sleeve.qty,
                    "max_slippage_bps": BOT.p["max_slippage_bps"],
                })
                acted = True
            # Scale-in: add a tranche while the trend holds and the position
            # is up add_bps over its average entry (not on a bar that sold).
            if not acted and sleeve.qty > 0 \
                    and sleeve.tranches < BOT.p["max_tranches"] \
                    and sleeve.gain_bps(close) >= BOT.p["add_bps"] \
                    and sleeve.trend_still_up():
                amount = state.equity * BOT.p["weight_bps"] // 10000
                room = state.weight_room(sym)
                if amount > room:
                    amount = room
                if amount > cash_left:
                    amount = cash_left
                if amount >= min_notional and amount > 0:
                    orders.append({
                        "side": "buy",
                        "symbol": sym,
                        "notional_quote_units": amount,
                        "max_slippage_bps": BOT.p["max_slippage_bps"],
                    })
                    cash_left -= amount
            continue
        # Flat: enter only on a confirmed fresh uptrend.
        if sleeve.trend_up():
            amount = state.equity * BOT.p["weight_bps"] // 10000
            room = state.weight_room(sym)
            if amount > room:
                amount = room
            if amount > cash_left:
                amount = cash_left
            if amount >= min_notional and amount > 0:
                orders.append({
                    "side": "buy",
                    "symbol": sym,
                    "notional_quote_units": amount,
                    "max_slippage_bps": BOT.p["max_slippage_bps"],
                })
                cash_left -= amount
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)

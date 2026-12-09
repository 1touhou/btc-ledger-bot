# btc-ledger-bot — trend follower for make.fun's BTC Ledger bounty
#
# The bot trades ETH, SOL and RAY quoted in BTC on 15-minute candles.
# One line in per candle, one JSON decision out, standard library only.
#
# Idea
# ----
# The score is final BTC times (1 - worst drawdown), so a bot must both
# make money and avoid deep holes. Single-candle momentum whipsaws: every
# 0.3% fee round trip eats the edge, and fills land a candle late. This bot
# therefore trades rarely, on a slow trend, and only leaves a position on a
# trailing stop:
#
#   * Per asset, keep the log of every close seen and the 18-candle (4.5 h)
#     and 48-candle (12 h) moving averages of it.
#   * Enter when the fast average is above the slow average: the asset is
#     in a sustained uptrend against BTC. Buy 33% of total holdings, so
#     all three assets can be held at once without ever over-committing
#     the BTC balance (3 x 33% = 99%).
#   * While holding, remember the highest log close since the fill. Exit
#     the whole position when the close falls 5% below that peak. No
#     moving-average exit: in the practice window the price oscillates
#     around its averages, and any average-based exit churns in and out
#     and pays the fee for nothing.
#   * After an exit the asset can be bought again as soon as the trend
#     condition is true again, so a shake-out does not strand the bot in
#     cash while the trend resumes.
#
# Why the numbers: on the practice window (2026-12-01..04) every
# moving-average exit variant scored below the trailing-stop-only one,
# and 18/48 with a 5% stop was the most stable across the window's two
# halves and a time-reversed (falling) stress copy of the window, where
# it kept a 0.97 score while plain buy-and-hold fell to 0.82. A 5% stop
# is wide against the ~0.3-0.5% typical 15-minute move, so it fires on
# real reversals, not noise.
#
# Revision (2026-12-09): the fast average was 12 closes (3 h). Raising
# it to 18 (4.5 h) was tested on the full window, both halves, the
# time-reversed window, and synthetic crash (+drift -0.1%/step),
# rally (+0.1%/step) and flat (detrended) windows. 18/48 beat 12/48 on
# six of the seven windows (full 1.0611 -> 1.0616, first half 0.9853 ->
# 0.9858, second half 1.0576 -> 1.0633, reversed 0.9687 -> 0.9699,
# crash 0.9486 -> 0.9507, flat 0.9882 -> 0.9896; rally unchanged at
# 1.3555), and the whole 16-22 range beats 12/48, so 18 is the middle
# of a plateau, not a point optimum. The slower fast average demands
# the trend persist longer before committing: in the practice window
# it skips ETH's early step-59 crossover (a false start before a dip)
# and only buys ETH at step 109, after the dip. Everything else --
# 48-candle slow average, 33% entries, 5% trailing stop -- is unchanged.
#
# Ledger bookkeeping
# ------------------
# The bot mirrors the replay's accounting for its own trades, from the
# candles it has seen and the orders it has sent, so it always knows
# whether it really holds an asset and how much BTC it really has:
#
#   * total holdings E = BTC balance + sum of positions at latest close.
#   * a buy of N% spends floor(E * N / 100); it fills at the next
#     candle's open as floor(floor(spend * 9970 / 10000) * 10^12 / open)
#     units, and the BTC balance falls by the spend at the fill.
#   * a sell of N% sells floor(E * N / 100) worth at the latest close
#     (or the whole position if smaller); it fills at the next open and
#     the balance rises by floor(value * 9970 / 10000).
#   * an order fills only when the asset's next line closes exactly one
#     step (15 minutes) after the line it was decided on; a gap means
#     the order was rejected and nothing changed.
#
# Keeping this ledger means a buy is never sent that the replay would
# reject for insufficient BTC, and the bot never believes it holds an
# asset it does not. All arithmetic on money is exact integers (pBTC
# and 10^-12 units); floats are used only for the log-price averages
# that drive the trend decision.
#
# Protocol (agent-fun/btc-ledger/v1): stdin lines look like
#   {"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...",
#    "close":"...","volume":"0"}
# with prices as decimal integer strings in pBTC per whole unit, one
# line per asset per step in the order ETH, SOL, RAY. Each line is
# answered with exactly one line:
#   {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}
# with N a whole number from 20 to 100. A line that cannot be read is
# answered with a hold. Nothing else is ever written to stdout, and
# the program exits when stdin closes.

import json
import math
import sys

STEP_MS = 15 * 60_000          # one candle step
PBTC = 10 ** 12                # pBTC per BTC; also 10^-12 units per unit
START_PBTC = PBTC              # the 1 BTC of paper money
FEE_NUM = 9970                 # 0.3% fee: keep 9970 of every 10000
FEE_DEN = 10_000

FAST_N = 18                    # fast average: 18 closes = 4.5 hours
SLOW_N = 48                    # slow average: 48 closes = 12 hours
BUY_PCT = 33                   # percent of total holdings per entry
STOP_LOG = math.log(1.0 - 0.05)  # trailing stop: 5% below the peak close

HOLD = {"action": "hold"}


def after_fee(amount):
    """The part of a pBTC amount left after the 0.3% fee, floored."""
    return amount * FEE_NUM // FEE_DEN


def value_pbtc(qty, price):
    """The pBTC that qty (in 10^-12 units) is worth at price pBTC/unit."""
    return qty * price // PBTC


class AssetState:
    """One asset's price history, position, and any order waiting to fill."""

    def __init__(self):
        self.closes = []        # log closes, oldest first
        self.fast_sum = 0.0     # sum of the last FAST_N log closes
        self.slow_sum = 0.0     # sum of the last SLOW_N log closes
        self.qty = 0            # units held, in 10^-12 units
        self.latest_close = 0   # latest close seen, pBTC per unit
        self.pending = None     # (side, t_decided, amount) or None
        self.peak = None        # highest log close while holding

    def note_close(self, close_pbtc):
        """Record a candle's close; keep the moving-average sums current."""
        log_close = math.log(close_pbtc)
        self.closes.append(log_close)
        self.fast_sum += log_close
        self.slow_sum += log_close
        if len(self.closes) > FAST_N:
            self.fast_sum -= self.closes[-FAST_N - 1]
        if len(self.closes) > SLOW_N:
            self.slow_sum -= self.closes[-SLOW_N - 1]
        self.latest_close = close_pbtc
        return log_close

    def averages(self):
        """(fast average, slow average) of log closes, or (None, None)."""
        if len(self.closes) < SLOW_N:
            return None, None
        return self.fast_sum / FAST_N, self.slow_sum / SLOW_N


class Bot:
    def __init__(self):
        self.btc = START_PBTC
        self.assets = {}

    def state(self, asset):
        st = self.assets.get(asset)
        if st is None:
            st = self.assets[asset] = AssetState()
        return st

    def holdings(self):
        """Total holdings E: BTC balance plus positions at latest close."""
        total = self.btc
        for st in self.assets.values():
            if st.qty:
                total += value_pbtc(st.qty, st.latest_close)
        return total

    def settle_pending(self, st, candle):
        """Apply the fill of an order decided on this asset's previous
        line, if this candle is the very next step. A gap means the
        order was rejected and nothing changed."""
        pending = st.pending
        st.pending = None
        if pending is None:
            return
        side, t_decided, amount = pending
        if candle["t"] != t_decided + STEP_MS:
            return
        if side == "buy":
            qty = after_fee(amount) * PBTC // candle["open"]
            if qty == 0:
                return
            self.btc -= amount
            st.qty += qty
            st.peak = math.log(candle["close"])
        else:
            proceeds = after_fee(value_pbtc(amount, candle["open"]))
            self.btc += proceeds
            st.qty -= amount
            st.peak = None

    def decide(self, candle):
        asset = candle["asset"]
        st = self.state(asset)
        self.settle_pending(st, candle)
        log_close = st.note_close(candle["close"])
        if st.qty:
            if log_close > st.peak:
                st.peak = log_close
            if log_close < st.peak + STOP_LOG:
                # Trailing stop: sell the whole position.
                qty = st.qty
                st.pending = ("sell", candle["t"], qty)
                return {"action": "sell", "pct": 100}
            return HOLD
        fast, slow = st.averages()
        if fast is None or fast <= slow:
            return HOLD
        # Uptrend confirmed: buy BUY_PCT of total holdings, if the BTC
        # balance (less buys still waiting to fill) can pay for it.
        spend = self.holdings() * BUY_PCT // 100
        waiting = 0
        for other in self.assets.values():
            if other.pending is not None and other.pending[0] == "buy":
                waiting += other.pending[2]
        if spend > self.btc - waiting or spend <= 0:
            return HOLD
        st.pending = ("buy", candle["t"], spend)
        return {"action": "buy", "pct": BUY_PCT}


def parse_candle(line):
    """A candle line as ints, or None when the line cannot be read."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    open_, close = c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return None
    for price in (open_, close):
        if (not isinstance(price, str) or not price.isascii()
                or not price.isdigit() or len(price) > 20):
            return None
    return {"asset": asset, "t": t, "open": int(open_), "close": int(close)}


def main():
    bot = Bot()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        candle = parse_candle(line)
        decision = bot.decide(candle) if candle is not None else HOLD
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


main()

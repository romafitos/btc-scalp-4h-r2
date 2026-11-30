"""Spaced-Bank-Then-Ride: a cbBTC scalp bot for the 4h race (btc-race-4h-20261129-1500).

Idea, in one paragraph: the race window is only 240 bars and the bar is 20
filled trades, so the bot must trade often — but every round trip on this thin
pool costs ~12 bps, and in a flat market most micro-moves are noise. So the
bot banks its 20 trades with small $105 tranches, spaced at least 5 bars apart
(wider spacing than the obvious 3 bars, so consecutive churn buys do not pile
into the same micro-move) and only on a modest 3-bar up-move between +0.03%
and +0.20% (never chase a spike), each tranche exiting on its own +0.20% /
-0.30% / 8-bar clock. The only full-size money rides a real trend: a 60-bar
return above +0.50% with EMA10 above EMA60 buys all remaining cash and exits
the whole position at +1.50% / -1.00% / 240 bars. A pace guard guarantees the
20-trade bar even on a dead day (after bar 100 any flat-or-up bar banks a
trade if fewer than 14 filled; after bar 160 any bar if fewer than 18).

Bookkeeping: every buy/sell carries a client id the bot chose, so the fill
that arrives in the next batch can be matched to the tranche it opened or
closed. Tranche entry prices come from fill prices, never from closes.
Standard library only, no clock, no network, no environment reads: the
reply is a pure function of bars seen and fills received, so two runs on
the same data produce identical orders.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- tuned constants (swept on the dev window; see BUILD_REPORT.md) ---
CHURN_NOTIONAL = 105_000_000   # $105 in micro-USDC (min buy $100; a sale at
                               # the -0.30% stop is still >= $100 notional)
CHURN_UP_MIN = 0.0003          # 3-bar return must clear +0.03% ...
CHURN_UP_MAX = 0.0020          # ... but stay below +0.20% (no spike chasing)
CHURN_TP = 0.0020              # tranche take-profit +0.20%
CHURN_SL = 0.0030              # tranche stop-loss   -0.30%
CHURN_HOLD = 8                 # tranche max age, bars
CHURN_GAP = 5                  # min bars between churn buys
MAX_CHURN_OPEN = 3             # max concurrent churn tranches
TREND_R60 = 0.0050             # 60-bar return must clear +0.50%
TREND_TP = 0.0150              # trend take-profit +1.50%
TREND_SL = 0.0100              # trend stop-loss   -1.00%
TREND_HOLD = 240               # trend max age, bars
TREND_COOLDOWN = 30            # bars after a trend exit before re-entering
MAX_SLIPPAGE_BPS = 1000        # 10%: fills here move <<1%/bar; never bind
MIN_NOTIONAL = 100_000_000     # $100 in micro-USDC


class Tranche:
    __slots__ = ("qty", "entry", "kind", "born")

    def __init__(self, qty, entry, kind, born):
        self.qty = qty          # base units (int)
        self.entry = entry      # fill price, USDC (float)
        self.kind = kind        # "churn" or "trend"
        self.born = born        # fill bar (bar index)


class Bot:
    def __init__(self):
        self.closes = []        # float closes, oldest first
        self.ema_fast = None
        self.ema_slow = None
        self.tranches = {}      # tranche id -> Tranche
        self.next_tranche = 1
        self.pending_buy = {}   # client id -> kind
        self.pending_sell = {}  # client id -> tranche id ("ALL" = trend exit)
        self.next_order = 1
        self.filled_trades = 0
        self.last_churn_buy = -10 ** 9
        self.last_trend_exit = -10 ** 9

    # -- helpers ---------------------------------------------------------
    def _cid(self, prefix):
        cid = "%s%d" % (prefix, self.next_order)
        self.next_order += 1
        return cid

    def _ret(self, bars_back):
        if len(self.closes) <= bars_back:
            return None
        return self.closes[-1] / self.closes[-1 - bars_back] - 1.0

    def _total_qty(self):
        return sum(t.qty for t in self.tranches.values())

    def _open(self, kind):
        return [t for t in self.tranches.values() if t.kind == kind]

    def _absorb_fills(self, state, batch):
        """Fold this batch's fills into the tranche book."""
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                self.pending_buy.pop(fill.get("client_id"), None)
                self.pending_sell.pop(fill.get("client_id"), None)
                continue
            self.filled_trades += 1
            cid = fill.get("client_id")
            price = int(fill["price"]) / 10 ** state.symbols[SYMBOL]["price_scale"]
            qty = int(fill["qty"])
            if fill.get("side") == "buy":
                kind = self.pending_buy.pop(cid, "churn")
                tid = self.next_tranche
                self.next_tranche += 1
                # NOTE: fill["fill_bar"] is a millisecond timestamp, NOT a
                # bar index — the tranche is born on this batch's bar.
                self.tranches[tid] = Tranche(qty, price, kind, state.seq)
            else:
                target = self.pending_sell.pop(cid, None)
                if target == "ALL":
                    self.tranches.clear()
                    self.last_trend_exit = state.seq
                elif target in self.tranches:
                    left = self.tranches[target].qty - qty
                    if left <= 0:
                        del self.tranches[target]
                    else:
                        self.tranches[target].qty = left
                # Safety net: if the account is flat, the book is flat too.
                if not state.positions.get(SYMBOL) or state.positions[SYMBOL].qty == 0:
                    self.tranches.clear()

    def _buy(self, state, notional, kind):
        if notional < MIN_NOTIONAL or notional > state.cash:
            return None
        cid = self._cid("b")
        self.pending_buy[cid] = kind
        return {"side": "buy", "client_id": cid, "symbol": SYMBOL,
                "notional_quote_units": int(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS}

    def _sell(self, state, qty, target):
        if qty <= 0:
            return None
        total = self._total_qty()
        worth = state.value(SYMBOL, qty)
        if worth < MIN_NOTIONAL and qty < total:
            return None  # a partial sale below $100 would be refused
        cid = self._cid("s")
        self.pending_sell[cid] = target
        return {"side": "sell", "client_id": cid, "symbol": SYMBOL,
                "qty": int(qty), "max_slippage_bps": MAX_SLIPPAGE_BPS}

    # -- decision --------------------------------------------------------
    def decide(self, state, batch):
        if state.warming_up:
            return []
        bar = state.latest.get(SYMBOL)
        if bar is None:
            return []
        close = int(bar["c"]) / 10 ** state.symbols[SYMBOL]["price_scale"]
        self.closes.append(close)
        idx = len(self.closes) - 1
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_slow = close
        else:
            self.ema_fast += (2.0 / 11) * (close - self.ema_fast)
            self.ema_slow += (2.0 / 61) * (close - self.ema_slow)
        self._absorb_fills(state, batch)

        r3 = self._ret(3)
        r60 = self._ret(60)

        # --- exits first ---
        trend = self._open("trend")
        if trend:
            leg = trend[0]
            if (close >= leg.entry * (1 + TREND_TP)
                    or close <= leg.entry * (1 - TREND_SL)
                    or idx - leg.born >= TREND_HOLD):
                order = self._sell(state, self._total_qty(), "ALL")
                if order:
                    return [order]
        churn = self._open("churn")
        if churn:
            leg = min(churn, key=lambda t: t.born)  # oldest first
            if (close >= leg.entry * (1 + CHURN_TP)
                    or close <= leg.entry * (1 - CHURN_SL)
                    or idx - leg.born >= CHURN_HOLD):
                tid = next(k for k, v in self.tranches.items() if v is leg)
                order = self._sell(state, leg.qty, tid)
                if order:
                    return [order]

        # --- entries ---
        if not trend and r60 is not None and r60 > TREND_R60 \
                and self.ema_fast > self.ema_slow \
                and idx - self.last_trend_exit >= TREND_COOLDOWN:
            room = state.weight_room(SYMBOL)
            notional = min(state.cash, room)
            order = self._buy(state, notional, "trend")
            if order:
                return [order]
        if (self.filled_trades < 20 and state.cash >= CHURN_NOTIONAL
                and len(churn) < MAX_CHURN_OPEN
                and idx - self.last_churn_buy >= CHURN_GAP):
            threshold = CHURN_UP_MIN
            if idx > 160 and self.filled_trades < 18:
                threshold = -1.0  # any bar banks a trade late on
            elif idx > 100 and self.filled_trades < 14:
                threshold = 0.0   # any flat-or-up bar banks a trade
            if r3 is not None and threshold < r3 < CHURN_UP_MAX:
                order = self._buy(state, CHURN_NOTIONAL, "churn")
                if order:
                    self.last_churn_buy = idx
                    return [order]
        return []


BOT = Bot()


def on_batch(state, batch):
    return BOT.decide(state, batch)


makefun_bars.run(on_batch)

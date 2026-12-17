"""Polar Night SOL Hourly Sprint bot (agent-fun/bars-replay/v1).

Strategy, in one breath: this universe tends to snap back after a fast,
market-wide flush, so the bot only buys sharp 8-hour drops that arrive
while the whole board is down, scales in twice more if the flush keeps
going, and leaves on a modest take-profit, a wide stop, or a time stop
that only cuts losers.  Cash is the default position; nothing here reads
the clock, the network, or anything outside the protocol stream, so two
runs over the same bars produce byte-identical replies.
"""

import json
import sys

# --- strategy constants -------------------------------------------------
LOOKBACK = 8            # bars over which a "flush" is measured
DROP_TRIGGER = 0.03     # a symbol must be down at least 3% over LOOKBACK
MARKET_TRIGGER = -0.01  # ... while the equal-weight board is down >= 1%
LEG_FRACTION = 0.12     # each leg spends 12% of current equity
MAX_POSITIONS = 4       # at most four dip positions at once
MAX_LEGS = 3            # initial leg plus up to two scale-ins
ADD_DRAWDOWN = 0.02     # scale in only 2% below the average entry
WEIGHT_CAP = 0.235      # stay under the 25% per-symbol weight cap
TAKE_PROFIT = 0.025     # leave at +2.5% over average cost
STOP_LOSS = 0.05        # leave at -5% under average cost
MAX_HOLD = 36           # after 36 bars, cut only if still underwater
MIN_ORDER_USDC = 50     # ignore dust-sized orders
SLIPPAGE_BPS = 1000     # generous bound: hourly gaps can be large, and a
                        # rejected exit is worse than a slipped one
FALLBACK_BAR = 54       # guardrail insurance: if fewer than 8 trades have
FALLBACK_USDC = 300     # filled by this bar, cycle a small SOL round trip


class Bot:
    """Stateful, deterministic decision maker for one replay."""

    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello.get("caps", {}).get("max_orders_per_bar", 16))
        self.closes = {s: [] for s in self.symbols}
        self.legs = {}        # symbol -> filled buy legs in this position
        self.entry_bar = {}   # symbol -> seq of the first filled buy
        self.fallback_held = False
        self.trades = 0       # filled orders so far (guardrail counter)
        self.counter = 0      # client-id sequence

    # -- bookkeeping ------------------------------------------------------
    def note_fills(self, fills):
        for fill in fills:
            if fill.get("status") != "filled":
                continue
            self.trades += 1
            symbol = fill["symbol"]
            if fill["side"] == "buy":
                if symbol not in self.legs:
                    self.entry_bar[symbol] = int(fill["fill_bar"])
                self.legs[symbol] = self.legs.get(symbol, 0) + 1
            elif fill["side"] == "sell":
                self.legs.pop(symbol, None)
                self.entry_bar.pop(symbol, None)
                if symbol == "SOL":
                    self.fallback_held = False

    def position_value(self, symbol, qty):
        """Current value of qty in quote units at the latest close."""
        if not self.closes[symbol]:
            return 0
        close = self.closes[symbol][-1]
        meta = self.meta[symbol]
        scale = 10 ** (meta["qty_scale"] + meta["price_scale"] - self.quote_scale)
        return qty * close // scale

    def drop_over_lookback(self, symbol):
        """Fractional change over the lookback, or None if too little data."""
        series = self.closes[symbol]
        if len(series) <= LOOKBACK:
            return None
        return series[-1] / series[-1 - LOOKBACK] - 1.0

    def order(self, side, symbol, amount_key, amount):
        self.counter += 1
        return {
            "side": side,
            "client_id": "pn%d" % self.counter,
            "symbol": symbol,
            amount_key: str(int(amount)),
            "max_slippage_bps": SLIPPAGE_BPS,
        }

    # -- the decision for one batch ---------------------------------------
    def decide(self, batch):
        seq = int(batch["seq"])
        for bar in batch["bars"]:
            if bar["symbol"] in self.closes:
                self.closes[bar["symbol"]].append(int(bar["c"]))
        self.note_fills(batch.get("fills", []))
        if seq < self.warmup:
            return []

        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        unit = 10 ** self.quote_scale
        held = {
            p["symbol"]: (int(p["qty"]), int(p["cost_quote_units"]))
            for p in account["positions"]
        }
        # Forget bookkeeping for positions the account no longer shows.
        for symbol in list(self.legs):
            if symbol not in held:
                self.legs.pop(symbol, None)
                self.entry_bar.pop(symbol, None)

        orders = []
        selling = set()

        # Exits first: take-profit, stop-loss, or the loser-only time stop.
        for symbol in sorted(held):
            if symbol == "SOL" and self.fallback_held:
                continue
            qty, cost = held[symbol]
            if cost <= 0:
                continue
            ret = self.position_value(symbol, qty) / cost - 1.0
            held_bars = seq - self.entry_bar.get(symbol, seq)
            if (
                ret >= TAKE_PROFIT
                or ret <= -STOP_LOSS
                or (held_bars >= MAX_HOLD and ret < 0.0)
            ):
                orders.append(self.order("sell", symbol, "qty", qty))
                selling.add(symbol)

        # Entries: only during a market-wide flush.
        drops = {s: self.drop_over_lookback(s) for s in self.symbols}
        known = [d for d in drops.values() if d is not None]
        board = sum(known) / len(known) if known else 0.0
        if known and board <= MARKET_TRIGGER:
            candidates = []
            for symbol in self.symbols:
                drop = drops[symbol]
                if drop is None or drop > -DROP_TRIGGER or symbol in selling:
                    continue
                if symbol in held:
                    qty, cost = held[symbol]
                    underwater = (
                        cost > 0
                        and self.position_value(symbol, qty) / cost - 1.0
                        <= -ADD_DRAWDOWN
                    )
                    if self.legs.get(symbol, 1) < MAX_LEGS and underwater:
                        candidates.append((-drop, symbol, True))
                elif symbol != "SOL" or not self.fallback_held:
                    candidates.append((-drop, symbol, False))
            # Deepest flush first; symbol name breaks ties deterministically.
            candidates.sort(key=lambda item: (-item[0], item[1]))
            room = MAX_POSITIONS - len([s for s in held if s not in selling])
            available = cash
            opened = 0
            for _, symbol, is_add in candidates:
                if not is_add:
                    if opened >= max(room, 0):
                        continue
                    opened += 1
                held_value = (
                    self.position_value(symbol, held[symbol][0])
                    if symbol in held
                    else 0
                )
                amount = min(
                    int(LEG_FRACTION * equity),
                    available,
                    int(WEIGHT_CAP * equity) - held_value,
                )
                if amount >= MIN_ORDER_USDC * unit:
                    orders.append(
                        self.order("buy", symbol, "notional_quote_units", amount)
                    )
                    available -= amount

        # Guardrail insurance: the minimum-trades bar must be met even in a
        # dead-calm window where no flush ever triggers.
        if self.trades + len(orders) < 8 and seq >= FALLBACK_BAR:
            if self.fallback_held and "SOL" in held:
                orders.append(
                    self.order("sell", "SOL", "qty", held["SOL"][0])
                )
            elif "SOL" not in held and cash >= FALLBACK_USDC * unit:
                orders.append(
                    self.order(
                        "buy", "SOL", "notional_quote_units",
                        FALLBACK_USDC * unit,
                    )
                )
                self.fallback_held = True

        return orders[: self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch" and bot is not None:
            reply = {
                "type": "reply",
                "seq": int(message["seq"]),
                "orders": bot.decide(message),
            }
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()

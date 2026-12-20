#!/usr/bin/env python3
"""Hourly Solana bars bot, 20 December edition.

Idea in one breath: buy strength per unit of wobble. A symbol
qualifies when its 18-hour gain and its 72-hour gain both point
up and the newest bar did not jump like a thin pool; among the
qualifiers the bot ranks by gain divided by hourly volatility,
holds at most four names in equal weight, and reviews every six
bars. When nothing qualifies it holds cash, which is also a
position. Sells go out on the review bar and buys wait for the
next bar, because sale proceeds cannot fund a same-bar purchase.
"""
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vendor"))
import makefun_bars  # noqa: E402

# Revision pass, 20 December: the volatility divisor keeps a
# calm climber ahead of a jumpy one, and the one-percent fast-gain
# floor stops the bot churning on noise that only looks like a
# trend because the pool is thin and the hour was quiet.
# Second look, same morning: four names rather than three spreads
# a single bad hour across the book without diluting the signal,
# and a six-bar review is frequent enough to leave a fading name
# before the slow window has finished agreeing that it faded.
FAST = 18          # hours of momentum that must be positive
SLOW = 72          # hours of trend that must agree
REVIEW = 6         # bars between portfolio reviews
MAX_NAMES = 4      # diversified, but still concentrated
SLIP = 250         # basis points of slippage we will tolerate
JUMP_LIMIT = 0.12  # one bar moving more than this smells thin
MIN_GAIN = 0.01    # fast gain must clear one percent

closes_by_symbol = {}
wanted = []
owes_buys = False


def hourly_returns(series):
    """Fractional move of each recent bar, oldest first."""
    tail = series[-FAST:]
    return [b / a - 1.0 for a, b in zip(tail, tail[1:]) if a > 0]


def score_symbol(series):
    """Gain per unit of wobble, or None when a gate fails.

    Gates: enough history, both windows up, the fast gain above
    MIN_GAIN, and no single-bar leap beyond JUMP_LIMIT. The
    score blends the fast gain with a quarter of the slow gain
    and divides by hourly volatility, so a calm climber beats a
    jumpy one with the same headline gain.
    """
    if len(series) <= SLOW:
        return None
    anchor_fast = series[-1 - FAST]
    anchor_slow = series[-1 - SLOW]
    if anchor_fast <= 0 or anchor_slow <= 0 or series[-2] <= 0:
        return None
    if abs(series[-1] / series[-2] - 1.0) > JUMP_LIMIT:
        return None
    fast_gain = series[-1] / anchor_fast - 1.0
    slow_gain = series[-1] / anchor_slow - 1.0
    if fast_gain <= MIN_GAIN or slow_gain <= 0:
        return None
    returns = hourly_returns(series)
    if len(returns) < 4:
        return None
    wobble = statistics.pstdev(returns)
    if wobble <= 0:
        return None
    return (fast_gain + slow_gain / 4.0) / (wobble + 0.002)


def pick_winners():
    """The best MAX_NAMES symbols right now, strongest first."""
    ranked = []
    for symbol, series in closes_by_symbol.items():
        score = score_symbol(series)
        if score is not None:
            ranked.append((score, symbol))
    ranked.sort(reverse=True)
    return [symbol for _score, symbol in ranked[:MAX_NAMES]]


def spend_cash(state, budget):
    """Split free cash evenly across the wanted names."""
    if not wanted or state.cash <= 0:
        return []
    each = state.cash // len(wanted)
    orders = []
    for symbol in wanted:
        if len(orders) >= budget:
            break
        room = state.weight_room(symbol)
        amount = each if each < room else room
        if amount > 0:
            orders.append({
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": SLIP,
            })
    return orders


def on_batch(state, batch):
    """Record bars; on review bars, rotate toward the winners."""
    global wanted, owes_buys
    for bar in batch["bars"]:
        closes_by_symbol.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    budget = state.hello["caps"]["max_orders_per_bar"]
    if owes_buys:
        owes_buys = False
        return spend_cash(state, budget)
    if (state.seq - state.warmup_bars) % REVIEW != 0:
        return []
    wanted = pick_winners()
    sells = []
    for symbol in sorted(state.positions):
        holding = state.positions[symbol]
        if symbol not in wanted and holding.qty > 0:
            if len(sells) < budget:
                sells.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": holding.qty,
                    "max_slippage_bps": SLIP,
                })
    if sells:
        owes_buys = True
        return sells
    return spend_cash(state, budget)


if __name__ == "__main__":
    makefun_bars.run(on_batch)

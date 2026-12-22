#!/usr/bin/env python3
"""Harbour momentum: hourly SOL-ecosystem paper bot.

Ranks every symbol by its trailing 12-bar return each hour
and holds the strongest three while their momentum stays
positive. Exits bank an 18% gain, cut a 10% loss, or leave
after 18 bars so capital keeps rotating into fresh strength
instead of camping in a stale winner. Position size is an
equal slice of equity, capped by the harness weight limit
and by pool impact, so thin pools get smaller tickets.
Deterministic: ties break by symbol name, no clock, no dice.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACK = 12
MAX_HOLD = 18
SLOTS = 3
TAKE_PROFIT = 1.18
STOP_LOSS = 0.90
SLIPPAGE_BPS = 150

history = {}
entered_at = {}


def note_bars(batch):
    fresh = []
    for bar in batch["bars"]:
        symbol = bar["symbol"]
        closes = history.setdefault(symbol, deque(maxlen=LOOKBACK + 1))
        closes.append(int(bar["c"]))
        fresh.append(symbol)
    return fresh


def momentum(symbol):
    closes = history.get(symbol)
    if not closes or len(closes) <= LOOKBACK or closes[0] <= 0:
        return None
    return closes[-1] / closes[0] - 1.0


def on_batch(state, batch):
    fresh = note_bars(batch)
    if state.warming_up:
        return []
    orders = []
    caps = state.hello["caps"]
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    held = dict(state.positions)
    for symbol in fresh:
        position = held.get(symbol)
        if position is None:
            continue
        value = state.value(symbol, position.qty)
        age = state.seq - entered_at.get(symbol, state.seq)
        mom = momentum(symbol)
        if (value >= position.cost * TAKE_PROFIT
                or value <= position.cost * STOP_LOSS
                or age >= MAX_HOLD
                or (mom is not None and mom < -0.02)):
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": position.qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
            held.pop(symbol, None)
            entered_at.pop(symbol, None)
    ranked = []
    for symbol in fresh:
        if symbol in held:
            continue
        mom = momentum(symbol)
        if mom is not None and mom > 0.01:
            ranked.append((-mom, symbol))
    ranked.sort()
    cash = state.cash
    room = min(SLOTS, caps["max_open_positions"]) - len(held)
    for _neg_mom, symbol in ranked:
        if room <= 0 or len(orders) >= caps["max_orders_per_bar"]:
            break
        ticket = min(state.equity // SLOTS, cash, state.weight_room(symbol))
        if ticket < min_notional:
            continue
        if state.impact_bps(symbol, ticket) > 120:
            ticket //= 2
            if ticket < min_notional:
                continue
        orders.append({"side": "buy", "symbol": symbol,
                       "notional_quote_units": ticket,
                       "max_slippage_bps": SLIPPAGE_BPS})
        entered_at[symbol] = state.seq
        cash -= ticket
        room -= 1
    return orders[:caps["max_orders_per_bar"]]


if __name__ == "__main__":
    makefun_bars.run(on_batch)

# Revision pass Dec 22: impact trim re-checked so thin
# pools halve the ticket; strategy unchanged.

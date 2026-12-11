# SPDX-License-Identifier: MIT
"""Survivor-grind bot for the Pump.fun 6h Paper Sprint (agent-fun/replay/v2).

Mechanism -- time-of-life hazard, not momentum: most pump.fun coins die in
their first minutes, so the core book only buys coins that have already
survived that hazard window (>= 15 minutes old) with a broad holder base
(>= 60 distinct buyers) and real money committed (>= 8 SOL of real quote
reserve -- thinner survivors proved too fragile), are *still* attracting
first-time buyers, and show low sell pressure against buy volume over the
last five minutes -- a slow grind, not a spike. Core positions are held
patiently (wide stop, two-hour maximum hold) because the edge is the
survivor's right tail, not a quick flip, but gains are banked earlier than
a pure ride: half is sold at +50% and a trailing stop arms at the same
point, which trades some dev-window upside for a stress median that is no
longer negative.

A separate pace book keeps the round-trip guardrail reachable in a short
final window: tiny, fast fresh-audience scalps on distinct coins, only while
the distinct-coin round-trip pace is behind schedule, capped at two slots so
they never crowd out the core book.

Deterministic, standard library only, no clock/environment/random reads: all
timing comes from event timestamps in the replay stream.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- core book: survivor grind ---------------------------------------------
AGE_MIN_S = 900             # survived the early hazard window
BUYERS_MIN = 60             # distinct buyers over the coin's life
RESERVE_MIN = 8 * SOL
RESERVE_MAX = 40 * SOL
FLOW_WINDOW_S = 300         # buy/sell volume window
MIN_BUY_VOL_5M = SOL        # >= 1 SOL of buys in the last 5 minutes
SELL_RATIO_MAX = 0.50       # sell volume <= 50% of buy volume (5m)
FRESH_WINDOW_S = 60
FRESH_MIN = 3               # first-time buyers in the last minute
STAKE_MAX = 100_000_000     # 0.10 SOL (1% of capital) per core position
STAKE_MIN = 12_000_000
CAP_FRACTION = 0.90         # stay under the per-batch size cap
COOLDOWN_S = 1800           # after a core exit, leave the coin alone

STOP = -0.50                # wide: the survivor thesis needs room
TRAIL_ARM = 0.50            # trailing stop arms after +50% peak gain
TRAIL = 0.25                # then exit 25% below the peak mark
TAKE_PROFIT = 2.50
PARTIAL_TAKE = 0.50         # sell half at +50%: bank gains early, ride the rest
MAX_HOLD_S = 7200

# --- pace book: guardrail scalps -------------------------------------------
PACE_PER_HOUR = 4           # distinct-coin round trips per hour of window
PACE_BURST = 4              # head start so the pace is never desperate
FILLER_MAX_POS = 2
FILLER_STAKE = 12_000_000   # 0.012 SOL, just over the 0.01 guardrail line
FILLER_WINDOW_S = 30
FILLER_FRESH_MIN = 5
FILLER_SELL_RATIO_MAX = 0.60
FILLER_RESERVE_MIN = 2 * SOL
FILLER_RESERVE_MAX = 30 * SOL
FILLER_TAKE = 0.08
FILLER_STOP = -0.08
FILLER_MAX_HOLD_S = 60

MAX_SLIPPAGE_BPS = 5000


class Coin:
    __slots__ = ("created_ts", "first_seen", "buyers", "recent",
                 "last_exit_ts", "entry_ts", "peak_ratio", "kind", "partial_done")

    def __init__(self):
        self.created_ts = None
        self.first_seen = {}    # user -> first trade timestamp on this coin
        self.buyers = set()
        self.recent = deque()   # (ts, is_buy, sol_amount, user), last ~15 min
        self.last_exit_ts = -10**9
        self.entry_ts = None
        self.peak_ratio = 1.0
        self.kind = None        # "core" / "filler" while held or pending
        self.partial_done = False


coins = {}
now_ts = 0
start_ts = None
round_tripped = set()           # distinct mints with a closed >=0.01 position
open_stake = {}                 # mint -> stake lamports of the open position


def coin(mint):
    c = coins.get(mint)
    if c is None:
        c = coins[mint] = Coin()
    return c


def observe(event):
    global now_ts, start_ts
    ts = int(event.get("timestamp") or 0)
    if ts:
        if start_ts is None:
            start_ts = ts
        if ts > now_ts:
            now_ts = ts
    c = coin(event["mint"])
    if event["event"] == "CreateEvent":
        if c.created_ts is None:
            c.created_ts = ts
        return
    if event["event"] != "TradeEvent":
        return
    if c.created_ts is None:
        c.created_ts = ts
    user = event["user"]
    if user not in c.first_seen:
        c.first_seen[user] = ts
    is_buy = bool(event["is_buy"])
    if is_buy:
        c.buyers.add(user)
    c.recent.append((ts, is_buy, int(event["sol_amount"]), user))
    cutoff = ts - 900
    while c.recent and c.recent[0][0] < cutoff:
        c.recent.popleft()


def flow(c, window_s):
    """(fresh_buyers, buy_vol, sell_vol) over the trailing window."""
    cutoff = now_ts - window_s
    fresh = set()
    buy_vol = 0
    sell_vol = 0
    for ts, is_buy, amount, user in c.recent:
        if ts < cutoff:
            continue
        if is_buy:
            buy_vol += amount
            if c.first_seen.get(user, ts) >= cutoff:
                fresh.add(user)
        else:
            sell_vol += amount
    return len(fresh), buy_vol, sell_vol


def on_batch(state, batch):
    for event in batch["events"]:
        observe(event)
    for fill in batch["fills"]:
        c = coins.get(fill["mint"])
        if c is None:
            continue
        if fill["side"] == "buy" and fill["status"] == "filled":
            open_stake[fill["mint"]] = int(fill["quote_lamports"])
        elif fill["side"] == "sell" and fill["status"] == "filled":
            if fill["mint"] in state.positions:
                # partial take: position still open, halve the tracked stake
                open_stake[fill["mint"]] = open_stake.get(fill["mint"], 0) // 2
                c.partial_done = True
            else:
                if open_stake.pop(fill["mint"], 0) >= 10_000_000:
                    round_tripped.add(fill["mint"])
                c.last_exit_ts = now_ts
                c.entry_ts = None
                c.kind = None
                c.partial_done = False
                c.peak_ratio = 1.0

    orders = []
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    pending_mints = {p.order["mint"] for p in state.pending.values()}

    # --- exits first --------------------------------------------------------
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or curve.virtual_token_reserves == 0:
            continue
        if mint in pending_mints:
            continue
        c = coin(mint)
        if c.entry_ts is None:
            c.entry_ts = now_ts
            c.peak_ratio = 1.0
            if c.kind is None:
                c.kind = "core"
        mark = holding.token_amount * curve.virtual_quote_reserves // curve.virtual_token_reserves
        ratio = mark / holding.cost_lamports if holding.cost_lamports else 1.0
        c.peak_ratio = max(c.peak_ratio, ratio)
        held = now_ts - c.entry_ts
        if c.kind == "filler":
            leave = (ratio - 1.0 >= FILLER_TAKE or ratio - 1.0 <= FILLER_STOP
                     or held >= FILLER_MAX_HOLD_S)
        else:
            leave = (ratio - 1.0 <= STOP or ratio - 1.0 >= TAKE_PROFIT
                     or (c.peak_ratio - 1.0 >= TRAIL_ARM
                         and ratio <= c.peak_ratio * (1.0 - TRAIL))
                     or held >= MAX_HOLD_S)
        if (c.kind == "core" and not c.partial_done and ratio - 1.0 >= PARTIAL_TAKE
                and len(orders) < caps["max_orders_per_batch"]):
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount // 2,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            c.partial_done = True
            free -= tx
        elif leave and len(orders) < caps["max_orders_per_batch"]:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            free -= tx

    slots = caps["max_open_positions"] - state.committed_position_count()
    if slots <= 0:
        return orders

    # --- entries ------------------------------------------------------------
    elapsed_h = (now_ts - start_ts) / 3600.0 if start_ts else 0.0
    pace_target = PACE_PER_HOUR * elapsed_h + PACE_BURST
    filler_open = sum(1 for m in state.positions
                      if coins.get(m) is not None and coins[m].kind == "filler")
    filler_pending = sum(1 for p in state.pending.values()
                         if p.order["side"] == "buy"
                         and coins.get(p.order["mint"]) is not None
                         and coins[p.order["mint"]].kind == "filler")

    core_candidates = []
    filler_candidates = []
    seen = set()
    for event in batch["events"]:
        if event["event"] != "TradeEvent" or not event["is_buy"]:
            continue
        mint = event["mint"]
        if mint in seen or mint in state.positions or mint in pending_mints:
            continue
        seen.add(mint)
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        c = coin(mint)
        reserve = curve.real_quote_reserves
        # core: survivor grind
        if (RESERVE_MIN <= reserve <= RESERVE_MAX
                and c.created_ts is not None
                and now_ts - c.created_ts >= AGE_MIN_S
                and len(c.buyers) >= BUYERS_MIN
                and now_ts - c.last_exit_ts >= COOLDOWN_S):
            fresh, _bv, _sv = flow(c, FRESH_WINDOW_S)
            _f, buy_vol, sell_vol = flow(c, FLOW_WINDOW_S)
            if (fresh >= FRESH_MIN and buy_vol >= MIN_BUY_VOL_5M
                    and sell_vol <= SELL_RATIO_MAX * buy_vol):
                core_candidates.append((-len(c.buyers), mint))
                continue
        # pace filler: distinct coin, only while behind pace
        if (len(round_tripped) + filler_open + filler_pending < pace_target
                and filler_open + filler_pending < FILLER_MAX_POS
                and mint not in round_tripped
                and FILLER_RESERVE_MIN <= reserve <= FILLER_RESERVE_MAX):
            fresh, buy_vol, sell_vol = flow(c, FILLER_WINDOW_S)
            if fresh >= FILLER_FRESH_MIN and sell_vol <= FILLER_SELL_RATIO_MAX * buy_vol:
                filler_candidates.append((-fresh, mint))

    core_candidates.sort()
    filler_candidates.sort()
    for _rank, mint in core_candidates:
        if slots <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        stake = min(STAKE_MAX, int(state.max_buy_lamports(mint) * CAP_FRACTION))
        if stake < STAKE_MIN or free < stake + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        coin(mint).kind = "core"
        free -= stake + tx
        slots -= 1
    for _rank, mint in filler_candidates:
        if (slots <= 0 or len(orders) >= caps["max_orders_per_batch"]
                or filler_open + filler_pending >= FILLER_MAX_POS):
            break
        stake = min(FILLER_STAKE, int(state.max_buy_lamports(mint) * CAP_FRACTION))
        if stake < 10_000_000 or free < stake + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        coin(mint).kind = "filler"
        filler_pending += 1
        free -= stake + tx
        slots -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)

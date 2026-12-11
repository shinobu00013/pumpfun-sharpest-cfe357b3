"""Early-surge sniper for the pump.fun 6h paper sprint.

Idea, in one paragraph: most new pump.fun coins fade within minutes, while a
small few catch a wave of early buying and run multiples. This bot watches
every fresh coin for a short window after creation and only steps in once the
tape itself confirms demand: a cluster of early buys adding up to real SOL
volume, from a wide crowd of distinct buyers, plus a price lift off the launch
level. It then risks a small fixed stake and sells into strength on a ladder — a third at +50%, half the rest
at +150%, the rest at +300% or on the trail — while a loser is cut at -20%
off the price actually paid. No coin is chased after its window closes, no
position is averaged down, and nothing is ever re-bought.

Determinism: every decision is a pure function of the batches the harness
sends. No clock, no environment reads, no unseeded randomness, and dicts are
only ever walked in insertion order.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing ---
STAKE_LAMPORTS = 100_000_000         # 0.10 SOL per coin: fewer, sharper bets
MIN_BUY_LAMPORTS = 10_000_000        # 0.01 SOL: smallest buy worth taking
SLIPPAGE_BPS = 1_000                 # 10% either way

# --- entry: what counts as confirmed early demand ---
# Dev-window evidence: coins that only drifted 1.10-1.50x in their first two
# minutes almost never ran again (1% ever hit 2x); the runners were the ones
# already up 2x+ while the window was still open. And breadth beats volume:
# coins that drew 100+ distinct early buyers hit 2x from the 1.5x crossing
# 77% of the time (49% hit 3x), against ~10% for coins with only 10-50
# buyers. So demand only counts when the move is already large, the buy flow
# is big and broad, and the crowd behind it is wide.
ENTRY_WINDOW_SLOTS = 600             # decide within ~2 minutes of creation
ENTRY_MIN_BUY_SOL = 2_000_000_000    # 2 SOL of early buy volume
ENTRY_MIN_BUY_TRADES = 12            # across at least 12 buy trades
ENTRY_MIN_BUYERS = 60                # across at least 60 distinct buyers
ENTRY_MIN_RISE = 1.50                # price at least 50% above launch
ENTRY_MAX_RISE = 4.00                # never chase a coin already up 4x

# --- exits: cut losers on the TRUE fill price, bank winners on a ladder ---
# Two lessons from the dev grades: (a) holding losers through dips to a
# -60% line or a long stale window bled more than cutting at -15% did, so the
# cut stays tight; (b) the price on the batch that triggers a buy is NOT the
# price paid — the fill lands two slots later, often much higher in a fast
# rise — so every multiple below is measured off the real cost basis taken
# from the account once the fill shows up, not off the trigger price.
# A third lesson: banking a third at +50% cost more in missed upside than it
# saved, and every extra sell pays its own curve fee — so the ladder was cut
# to two rungs, half at the double and the rest at 4x or on the trail. That
# graded worse than the three-rung ladder, so the three rungs are back.
STOP_LOSS = 0.80                     # down 20% from the price actually paid: out
LADDER_FIRST_AT = 1.50               # +50%: bank a third of the tokens
LADDER_SECOND_AT = 2.50              # +150%: bank half of what is left
LADDER_LAST_AT = 4.00                # +300%: bank the rest
TRAIL_BELOW_PEAK = 0.70              # after +150%, a 30% pullback off the peak: out
STALE_SLOTS = 2_000                 # held this long and still under +10%: out
STALE_BELOW = 1.10

# A buy whose fill has not shown up after this many batches is treated as lost.
BUY_GRACE_BATCHES = 10


def curve_price(curve):
    """SOL per token from the curve's virtual reserves; 0 when unusable."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


# mint -> {"created_slot", "price0", "buy_sol", "buy_trades", "buyers"}
candidates = {}
# mint -> {"entry_price", "peak", "rung", "entry_slot", "buy_seq", "held"}
book = {}
# client_id -> (mint, side): orders we sent and whose fill has not arrived
sent = {}
# mints with a sell currently in flight
pending_sells = set()

stats = {"buys": 0, "sells": 0, "rejected": 0, "batches": 0}


def note_fill(batch):
    """Fold this batch's fills into our sent-order book."""
    for fill in batch["fills"]:
        rec = sent.pop(fill["client_id"], None)
        if rec is None:
            continue
        mint, side = rec
        if fill.get("status") == "rejected":
            stats["rejected"] += 1
            if side == "sell":
                pending_sells.discard(mint)
            else:
                entry = book.get(mint)
                if entry is not None and not entry["held"]:
                    del book[mint]
        elif side == "sell":
            pending_sells.discard(mint)


def track_events(state, batch):
    """Register creations and early buy flow from this batch's events."""
    slot = batch["slot"]
    for event in batch["events"]:
        kind = event["event"]
        mint = event["mint"]
        if kind == "CreateEvent":
            if mint not in candidates and mint not in book:
                price0 = curve_price(state.curves.get(mint))
                if price0 <= 0.0:
                    vq = int(event["virtual_sol_reserves"])
                    vt = int(event["virtual_token_reserves"])
                    price0 = (vq / vt) if vt > 0 else 0.0
                if price0 > 0.0:
                    candidates[mint] = {
                        "created_slot": slot,
                        "price0": price0,
                        "buy_sol": 0,
                        "buy_trades": 0,
                        "buyers": set(),
                    }
        elif kind == "TradeEvent" and event.get("is_buy"):
            cand = candidates.get(mint)
            if cand is not None and slot - cand["created_slot"] <= ENTRY_WINDOW_SLOTS:
                cand["buy_sol"] += int(event["sol_amount"])
                cand["buy_trades"] += 1
                cand["buyers"].add(event["user"])


def prune_candidates(state, slot):
    """Drop candidates whose window closed, that completed, or that we hold."""
    for mint in list(candidates):
        cand = candidates[mint]
        curve = state.curves.get(mint)
        if (
            mint in book
            or curve is None
            or curve.complete
            or slot - cand["created_slot"] > ENTRY_WINDOW_SLOTS
        ):
            del candidates[mint]


def reconcile_book(state, seq):
    """Drop book entries the market already closed, or buys that never filled."""
    for mint in list(book):
        entry = book[mint]
        if mint in state.positions:
            if not entry["held"]:
                # First sight of the filled position: re-base every exit
                # multiple off the price actually paid, not the trigger price.
                # cost_lamports is SOL spent; divide by the token units held.
                holding = state.positions[mint]
                if holding.token_amount > 0 and holding.cost_lamports > 0:
                    basis = (holding.cost_lamports / SOL) / holding.token_amount
                    if basis > 0.0:
                        entry["entry_price"] = basis
                        entry["peak"] = basis
            entry["held"] = True
            continue
        if mint in pending_sells:
            continue
        if not entry["held"]:
            if seq - entry["buy_seq"] > BUY_GRACE_BATCHES:
                del book[mint]
        else:
            # Was held, no sell of ours in flight, and the tokens are gone:
            # the harness closed it (curve completed or window flattened).
            del book[mint]


def plan_exits(state, batch, orders):
    """Sell rules for every held coin. Appends sell orders; returns nothing."""
    slot = batch["slot"]
    for mint in list(book):
        entry = book[mint]
        if not entry["held"] or mint in pending_sells:
            continue
        holding = state.positions.get(mint)
        if holding is None:
            continue
        curve = state.curves.get(mint)
        price = curve_price(curve)
        if price <= 0.0:
            continue
        if price > entry["peak"]:
            entry["peak"] = price
        entry_price = entry["entry_price"]
        tokens = holding.token_amount
        amount = 0
        if price <= STOP_LOSS * entry_price:
            amount = tokens
        elif entry["rung"] == 0 and price >= LADDER_FIRST_AT * entry_price:
            amount = tokens // 3
            entry["rung"] = 1
        elif entry["rung"] == 1 and price >= LADDER_SECOND_AT * entry_price:
            amount = tokens // 2
            entry["rung"] = 2
        elif entry["rung"] == 2 and price >= LADDER_LAST_AT * entry_price:
            amount = tokens
            entry["rung"] = 3
        elif entry["peak"] >= LADDER_SECOND_AT * entry_price:
            if price <= TRAIL_BELOW_PEAK * entry["peak"]:
                amount = tokens
        elif slot - entry["entry_slot"] >= STALE_SLOTS:
            if price < STALE_BELOW * entry_price:
                amount = tokens
        if amount <= 0:
            continue
        cid = state.client_id()
        orders.append(
            {
                "side": "sell",
                "client_id": cid,
                "mint": mint,
                "token_amount": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        sent[cid] = (mint, "sell")
        pending_sells.add(mint)
        stats["sells"] += 1
        if amount >= tokens:
            # Full exit: the book entry goes away once the fill confirms;
            # keep it until then so reconcile does not mistake it for a
            # harness close (pending_sells guards that).
            pass


def plan_entries(state, batch, orders):
    """Buy rules for candidates whose early demand just confirmed."""
    slot = batch["slot"]
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    for mint in list(candidates):
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        cand = candidates[mint]
        if state.committed_position_count() >= caps["max_open_positions"]:
            break
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if cand["buy_sol"] < ENTRY_MIN_BUY_SOL:
            continue
        if cand["buy_trades"] < ENTRY_MIN_BUY_TRADES:
            continue
        if len(cand["buyers"]) < ENTRY_MIN_BUYERS:
            continue
        price = curve_price(curve)
        if price <= 0.0:
            continue
        rise = price / cand["price0"]
        if rise < ENTRY_MIN_RISE or rise > ENTRY_MAX_RISE:
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY_LAMPORTS:
            continue
        amount = min(STAKE_LAMPORTS, cap)
        if free < amount + tx:
            continue
        cid = state.client_id()
        orders.append(
            {
                "side": "buy",
                "client_id": cid,
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        sent[cid] = (mint, "buy")
        book[mint] = {
            "entry_price": price,
            "peak": price,
            "rung": 0,
            "entry_slot": slot,
            "buy_seq": batch["seq"],
            "held": False,
        }
        del candidates[mint]
        free -= amount + tx
        stats["buys"] += 1


def on_batch(state, batch):
    stats["batches"] += 1
    note_fill(batch)
    track_events(state, batch)
    prune_candidates(state, batch["slot"])
    reconcile_book(state, batch["seq"])
    orders = []
    plan_exits(state, batch, orders)
    plan_entries(state, batch, orders)
    return orders


def on_done(state, done):
    cash = state.cash
    held = len(state.positions)
    print(
        f"[done] batches={stats['batches']} buys={stats['buys']} "
        f"sells={stats['sells']} rejected={stats['rejected']} "
        f"final_cash={cash} open_positions={held}",
        file=sys.stderr,
    )


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)

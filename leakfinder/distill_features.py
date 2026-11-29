"""Deterministic numeric features defined by the decision-time ledger."""
from collections import Counter, defaultdict
from statistics import fmean

from .importers import STREETS
from .vendor.common import RANK_VALUE
from .vendor.primitives import classify_known_hand


ACTIONS = ("check", "call", "bet", "raise")
RANKS = ("high_card", "pair", "two_pair", "trips", "straight", "flush", "full_house",
         "quads", "straight_flush")
POSITION = {p: i for i, p in enumerate(("SB", "BB", "UTG", "UTG1", "MP", "MP1", "MP2", "HJ",
                                          "CO", "BTN", "BTN/SB"))}
FEATURE_VERSION = "plo4-distilled-prefix-v1"
ENRICHED_FIELDS = {
    "acting_stack_bb", "min_effective_stack_bb", "highest_pocket_pair", "largest_pocket_gap",
    "pocket_rank_span", "board_high_rank", "board_rank_span", "highest_paired_board_rank",
    "nut_out_fraction", "same_suit_with_high_card",
}


def action_fraction(facts):
    action = facts["recorded_hero_action"]
    pot, faced = facts["pot_bb"], facts["to_call_bb"]
    if action["action"] == "raise" and pot + faced:
        return (action["paid_bb"] - faced) / (pot + faced)
    return action["paid_bb"] / pot if pot else None


def line_facts(facts):
    """Return the street prefix, current price and position against live players."""
    active = {seat["position"] for seat in facts["seats"]}
    committed = defaultdict(float)
    walked = {}
    pot = 0.
    current = None
    facing = None

    def start(street):
        committed.clear()
        walked[street] = {"players_at_start": len(active), "bets": 0, "raises": 0,
                          "aggressor": None, "sizes": []}

    for action in facts["history"]:
        street, actor, kind = action["street"], action["position"], action["action"]
        paid = action["paid_bb"]
        if street != current:
            current = street
            facing = None
            start(street)
        ledger = walked[street]
        if kind == "bet" or kind == "raise":
            owed = max(committed.values(), default=0.) - committed[actor] if kind == "raise" else 0.
            facing = (paid - owed) / (pot + owed) if pot + owed > 0. else None
            ledger["aggressor"] = actor
            ledger[kind + "s"] += 1
            ledger["sizes"].append(facing)
        if kind == "return":
            paid = -paid
        if kind != "posts_ante":
            committed[actor] += paid
        if kind == "fold":
            active.discard(actor)
        pot += paid
    street = facts["street"]
    if street != current:
        for visible in STREETS[STREETS.index(current) + 1 if current is not None else 0:STREETS.index(street) + 1]:
            start(visible)
        facing = None
    hero = facts["hero_position"]
    others = [seat["position"] for seat in facts["seats"]
              if seat["in_hand"] and not seat["all_in"] and seat["position"] != hero]
    last = (max(POSITION[p] for p in others)
            if others and all(p in POSITION for p in others) else None)
    order = POSITION.get(hero)
    return {"streets": walked, "in_position": order > last if last is not None and order is not None else None,
            "facing_fraction": facing if facts["to_call_bb"] > 0 else None}


def features(facts, *, enriched=False):
    """Use only the actor's four cards, current board, and the validated prefix."""
    line = line_facts(facts)
    post = facts["postflop_facts"] or {}
    draws = post.get("next_card_counts") or {}
    sprs = tuple(facts["spr_at_start_of_street_by_opponent"].values())
    pocket = classify_known_hand(facts["cards"])
    suits = sorted(Counter(card[1] for card in facts["cards"]).values(), reverse=True)
    ranks = sorted((RANK_VALUE[card[0]] for card in facts["cards"]), reverse=True)
    action = facts["recorded_hero_action"]
    straight_pairs = post.get("top_straight_pairs_without_hero_removal")
    pot = facts["pot_bb"]
    facing_bb = facts["to_call_bb"]
    result = {
        "street": STREETS.index(facts["street"]),
        "position": POSITION.get(facts["hero_position"]),
        "in_position": line["in_position"],
        "action": ACTIONS.index(action["action"]) if action["action"] in ACTIONS else None,
        "paid_bb": action["paid_bb"], "raise_to_bb": action["raise_to_bb"],
        "action_fraction": action_fraction(facts),
        "all_in": action["all_in"], "pot_bb": pot, "faced_bb": facing_bb,
        "faced_fraction": line["facing_fraction"],
        "pot_odds": facts["pot_odds_equity_fraction_before_fees"], "players": facts["players_in_pot"],
        "spr_min": min(sprs, default=None), "spr_max": max(sprs, default=None),
        "made": RANKS.index(post["category"]) if post else None,
        "nuts": post.get("nuts_now"), "nut_outs": draws.get("to_nuts"),
        "hold_nut_outs": draws.get("retain_nuts"), "improve_outs": draws.get("stronger_rank"),
        "category_outs": draws.get("higher_category"),
        "board_paired": post.get("board_paired"),
        "max_board_suit": max(post["board_suit_counts"].values()) if post else None,
        "straight_options": len(post["possible_straight_high_ranks"]) if post else None,
        "flush_blockers": (sum(map(len, post["nut_flush_cards_held_by_suit"].values())) if post else None),
        "straight_blockers": len(post["nut_straight_cards_held"]) if post else None,
        "straight_blocked_fraction": post["top_straight_pairs_blocked"]/straight_pairs if straight_pairs else None,
        "pairs": pocket["pairs"], "broadways": pocket["broadways"],
        "connected": pocket["connected_window"], "double_suited": pocket["double_suited"],
        "max_suit": suits[0], "second_suit": suits[1] if len(suits) > 1 else 0,
        "suited_ace": any(card[0] == "A"
                          and sum(c[1] == card[1] for c in facts["cards"]) >= 2 for card in facts["cards"]),
        "high_cards": pocket["high_cards"], "aaxx": pocket["is_aaxx"],
        "top_pocket_rank": ranks[0], "bottom_pocket_rank": ranks[-1],
    }
    for street in STREETS:
        info = line["streets"].get(street, {})
        sizes = [s for s in info.get("sizes", ()) if s is not None]
        start = street.lower()
        aggr = info.get("aggressor")
        result.update({
            f"{start}_players": info.get("players_at_start"),
            f"{start}_bets": info.get("bets"), f"{start}_raises": info.get("raises"),
            f"{start}_aggressor": POSITION.get(aggr), f"{start}_actor_aggressor": aggr == facts["hero_position"] if info else None,
            f"{start}_first_size": sizes[0] if sizes else None,
            f"{start}_last_size": sizes[-1] if sizes else None,
            f"{start}_max_size": max(sizes, default=None), f"{start}_mean_size": fmean(sizes) if sizes else None,
        })
    if enriched:
        acting_seat = next(seat for seat in facts["seats"] if seat["position"] == facts["hero_position"])
        acting_stack = acting_seat.get("stack_bb")
        live_stacks = [seat["stack_bb"] for seat in facts["seats"] if seat["in_hand"]
                       and seat["position"] != facts["hero_position"] and seat.get("stack_bb") is not None]
        pocket_counts = Counter(ranks)
        board = [RANK_VALUE[card[0]] for card in facts["board"]]
        board_counts = Counter(board)
        unique_ranks = sorted(pocket_counts)
        unseen = draws.get("unseen_cards")
        nut_outs = draws.get("to_nuts")
        result.update({
            "acting_stack_bb": acting_stack,
            "min_effective_stack_bb": min(acting_stack, *live_stacks) if acting_stack is not None and live_stacks else None,
            "highest_pocket_pair": max((rank for rank, count in pocket_counts.items() if count >= 2), default=0),
            "largest_pocket_gap": max((b-a for a,b in zip(unique_ranks, unique_ranks[1:])), default=0),
            "pocket_rank_span": ranks[0]-ranks[-1],
            "board_high_rank": max(board, default=None),
            "board_rank_span": max(board)-min(board) if board else None,
            "highest_paired_board_rank": max((rank for rank,count in board_counts.items() if count >= 2), default=0) if board else None,
            "nut_out_fraction": nut_outs/unseen if unseen and nut_outs is not None else None,
            "same_suit_with_high_card": max((RANK_VALUE[c[0]] for c in facts["cards"]
                                             if sum(other[1] == c[1] for other in facts["cards"]) >= 2), default=0),
        })
        if not ENRICHED_FIELDS <= result.keys():
            raise ValueError("Incomplete enriched feature set.")
    return result

"""Construct the only fields allowed in a judge request."""

from collections import Counter, defaultdict
from copy import deepcopy
from functools import lru_cache
from itertools import combinations
from math import isfinite

from .importers import STREETS
from .river_holdings import CARD_ID, DECK, RANKS, UNIT, WINDOWS, _kickers, _score, _scores

ACTIONS = {"fold", "check", "call", "bet", "raise"}
POSTS = {"posts_ante", "posts_sb", "posts_bb", "return"}
POSITIONS = {
    "BTN/SB",
    "BTN",
    "SB",
    "BB",
    "UTG",
    "UTG1",
    "MP",
    "MP1",
    "MP2",
    "HJ",
    "CO",
    *(f"P{i}" for i in range(1, 11)),
}
CATEGORIES = (
    "high_card",
    "pair",
    "two_pair",
    "trips",
    "straight",
    "flush",
    "full_house",
    "quads",
    "straight_flush",
)


def blockers(hole, board):
    off_board = set(DECK) - set(board)
    flush = {}
    for suit, count in Counter(c[1] for c in board).items():
        if count >= 3:
            best_pair = sorted(
                (c for c in off_board if c[1] == suit),
                key=lambda c: RANKS.index(c[0]),
                reverse=True,
            )[:2]
            flush[suit] = sorted(set(best_pair) & set(hole))
    ranks = {RANKS.index(c[0]) for c in board}
    available_ranks = {RANKS.index(c[0]) for c in off_board}
    high_cards = []
    best_pairs = set()
    for high, window in WINDOWS:
        pairs = {
            tuple(p)
            for p in combinations(sorted(window & available_ranks), 2)
            if window.difference(p) <= ranks
        }
        if pairs:
            high_cards.append(RANKS[high])
            if not best_pairs:
                best_pairs = pairs
    removed = total = 0
    for pair in best_pairs:
        each = [[c for c in off_board if c[0] == RANKS[r]] for r in pair]
        for left in each[0]:
            for right in each[1]:
                total += 1
                removed += left in hole or right in hole
    held = [c for c in hole if any(RANKS.index(c[0]) in p for p in best_pairs)]
    return high_cards, flush, sorted(held), removed, total


def card_facts(hole, board):
    return deepcopy(_card_facts(tuple(hole), tuple(board)))


@lru_cache(maxsize=512)
def _card_facts(hole, board):
    if not board:
        return None
    pocket = tuple(CARD_ID[c] for c in hole)
    community = tuple(CARD_ID[c] for c in board)
    unseen = set(range(len(DECK))).difference(pocket, community)
    made, made_nut = card_score(pocket, community, unseen)
    rank, kickers = made // UNIT, _kickers(made)
    highs, flush, held, removed, total = blockers(hole, board)
    outs = None
    if len(board) < 5:
        outs = {
            "unseen_cards": len(unseen),
            "to_nuts": None if made_nut else 0,
            "retain_nuts": 0 if made_nut else None,
            "stronger_rank": 0,
            "higher_category": 0,
        }
        for card in unseen:
            score, next_nut = card_score(pocket, (*community, card), unseen, excluded=card)
            if next_nut:
                outs["retain_nuts" if made_nut else "to_nuts"] += 1
            outs["stronger_rank"] += score > made
            outs["higher_category"] += score // UNIT > rank
    return {
        "category": CATEGORIES[rank],
        "rank_tiebreak": [RANKS[k - 2] for k in kickers],
        "nuts_now": made_nut,
        "next_card_counts": outs,
        "board_paired": len({c[0] for c in board}) < len(board),
        "board_suit_counts": dict(sorted(Counter(c[1] for c in board).items())),
        "possible_straight_high_ranks": highs,
        "nut_flush_cards_held_by_suit": flush,
        "nut_straight_cards_held": held,
        "top_straight_pairs_blocked": removed,
        "top_straight_pairs_without_hero_removal": total,
    }


def card_score(pocket, board, unseen, *, excluded=None):
    """Reuse the same board scores for our four cards and the opposing pairs."""
    by_rank, by_suit = _scores(board)
    made = max(_score(a, b, by_rank, by_suit) for a, b in combinations(pocket, 2))
    available = (card for card in unseen if card != excluded)
    is_nut = all(_score(a, b, by_rank, by_suit) <= made for a, b in combinations(available, 2))
    return made, is_nut


def project(event, snap):
    """Only dealt Hero cards, board visible now, and prior ledger actions cross this boundary."""
    positions = {s.name: s.position for s in snap.seats}
    value = lambda chips: round(chips / snap.bb, 6)
    paid = defaultdict(int)
    history = []
    street_opening_pot = 0
    street_payments = defaultdict(int)
    for a in snap.history:
        delta = -a.amount if a.action == "return" else a.amount
        paid[a.name] += delta
        if a.street == snap.street and a.action not in {
            "posts_sb",
            "posts_bb",
            "posts_ante",
        }:
            street_payments[a.name] += delta
        else:
            street_opening_pot += delta
        history.append(
            {
                "street": a.street,
                "position": positions[a.name],
                "action": a.action,
                "paid_bb": value(a.amount),
                "raise_to_bb": None if a.raised_to is None else value(a.raised_to),
                "all_in": a.all_in,
            }
        )
    if sum(paid.values()) != snap.pot:
        raise ValueError("History and pre-decision pot disagree.")
    cap = paid[snap.hero] + snap.to_call
    contestable = sum(min(cap, p) for p in paid.values())
    by_position = [s for s in snap.seats if s.live and not s.is_hero]
    hero = next(s for s in snap.seats if s.is_hero)
    spr = (
        {
            s.position: round(
                min(
                    s.stack + street_payments[s.name],
                    hero.stack + street_payments[hero.name],
                )
                / street_opening_pot,
                6,
            )
            for s in by_position
        }
        if street_opening_pot
        else {}
    )
    action = {
        "action": event.action,
        "paid_bb": value(event.amount),
        "all_in": event.allin,
        "raise_to_bb": value(hero.committed + event.amount)
        if event.action == "raise"
        else None,
    }
    payload = {
        "street": snap.street,
        "hero_position": positions[snap.hero],
        "cards": list(snap.hero_cards),
        "board": list(snap.board),
        "seats": [
            {
                "position": s.position,
                "stack_bb": value(s.stack),
                "in_hand": s.live,
                "all_in": s.all_in,
            }
            for s in snap.seats
        ],
        "history": history,
        "recorded_hero_action": action,
        "pot_bb": value(snap.pot),
        "contestable_pot_before_call_bb": value(contestable) if snap.to_call else None,
        "to_call_bb": value(snap.to_call),
        "can_raise_or_bet": snap.can_raise,
        "pot_odds_equity_fraction_before_fees": (
            round(snap.to_call / (contestable + snap.to_call), 8)
            if snap.to_call
            else None
        ),
        "players_in_pot": sum(s.live for s in snap.seats),
        "spr_at_start_of_street_by_opponent": spr,
        "postflop_facts": card_facts(snap.hero_cards, snap.board),
    }
    validate(payload)
    return payload


def fields(obj, expected):
    if type(obj) != dict or set(obj) != set(expected.split()):
        raise ValueError("Unexpected payload fields.")


def num(value):
    return type(value) in (float, int) and isfinite(value) and value >= 0


def validate(payload):
    """Validate nested allowlists again immediately before a network request."""
    fields(
        payload,
        """street hero_position cards board seats history recorded_hero_action pot_bb
           contestable_pot_before_call_bb to_call_bb can_raise_or_bet pot_odds_equity_fraction_before_fees
           players_in_pot spr_at_start_of_street_by_opponent postflop_facts""",
    )
    street = STREETS.index(payload["street"])
    cards, board = payload["cards"], payload["board"]

    def require(ok):
        if not ok:
            raise ValueError("Invalid pre-decision facts.")

    require(
        type(cards) is list
        and type(board) is list
        and len(cards) == 4
        and len(board) == (0, 3, 4, 5)[street]
        and all(c in DECK for c in cards + board)
        and len(set(cards + board)) == 4 + len(board)
    )
    positions = set()
    for seat in payload["seats"]:
        fields(seat, "position stack_bb in_hand all_in")
        pos = seat["position"]
        require(
            pos in POSITIONS
            and pos not in positions
            and num(seat["stack_bb"])
            and all(type(seat[k]) is bool for k in ("in_hand", "all_in"))
        )
        positions.add(pos)
    require(
        payload["hero_position"] in positions
        and type(payload["can_raise_or_bet"]) is bool
    )
    require(payload["players_in_pot"] == sum(s["in_hand"] for s in payload["seats"]))
    for k in (
        "pot_bb",
        "to_call_bb",
        "contestable_pot_before_call_bb",
        "pot_odds_equity_fraction_before_fees",
    ):
        require(
            num(payload[k])
            or (payload[k] is None and k not in {"pot_bb", "to_call_bb"})
        )
    require(
        all(
            p in positions and num(v)
            for p, v in payload["spr_at_start_of_street_by_opponent"].items()
        )
    )
    actions = payload["history"]
    for i, row in enumerate([*actions, payload["recorded_hero_action"]]):
        prefix = i < len(actions)
        fields(
            row,
            ("street position " if prefix else "")
            + "action paid_bb raise_to_bb all_in",
        )
        if prefix:
            require(
                STREETS.index(row["street"]) <= street and row["position"] in positions
            )
        require(
            row["action"] in ACTIONS | (POSTS if prefix else set())
            and num(row["paid_bb"])
            and type(row["all_in"]) is bool
            and (
                num(row["raise_to_bb"])
                if row["action"] == "raise"
                else row["raise_to_bb"] is None
            )
        )
    # Recompute rather than accept arbitrary strings, card lists or extra fields in evaluator facts.
    require(payload["postflop_facts"] == card_facts(cards, board))

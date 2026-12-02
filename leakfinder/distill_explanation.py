"""Render the played action and the PLO4 facts available at that decision."""
from collections import Counter
from itertools import combinations

from .distill_facts import CATEGORIES
from .river_holdings import CARD_ID, DECK, RANKS, UNIT, _kickers, _score, _scores
from .vendor.common import RANK_VALUE
from .vendor.primitives import best_plo_hand


RANK_NAMES = dict(zip(RANKS, ("two", "three", "four", "five", "six", "seven",
                             "eight", "nine", "ten", "jack", "queen", "king", "ace")))
SUITS = {"c": ("club", "♣"), "d": ("diamond", "♦"), "h": ("heart", "♥"), "s": ("spade", "♠")}
DRAW_RESULTS = {1: "a pair", 2: "two pair", 3: "trips", 4: "a straight", 5: "a flush",
                6: "a full house", 7: "quads", 8: "a straight flush"}


def plural(rank):
    return "sixes" if rank == "6" else RANK_NAMES[rank] + "s"


def bb(value):
    return f"{value:,.2f}".rstrip("0").rstrip(".") + " BB"


def card_text(card):
    return card[0] + SUITS[card[1]][1]


def suited_groups(cards):
    return {suit: sorted((c for c in cards if c[1] == suit), key=lambda c: RANK_VALUE[c[0]], reverse=True)
            for suit in SUITS}


def preflop_hand(cards):
    ranks = Counter(card[0] for card in cards)
    ranked = sorted((card[0] for card in cards), key=RANK_VALUE.__getitem__, reverse=True)
    paired = [rank for rank, count in ranks.items() if count == 2]
    values = sorted(RANK_VALUE[rank] for rank in ranks)
    span = values[-1] - values[0]
    if len(values) >= 3 and values[-1] == RANK_VALUE["A"]:
        span = min(span, values[-2] - 1)
    gaps = span - (len(values) - 1)
    rundowns = ("rundown", "one-gap rundown", "two-gap rundown")
    if len(paired) == 2:
        structure = "double-paired"
    elif paired:
        pair_rank = paired[0]
        structure = f"pair of {plural(pair_rank)}"
        if pair_rank != "A" and gaps <= 1:
            structure = f"paired {rundowns[gaps]} ({structure})"
    elif len(ranks) == 4:
        structure = rundowns[gaps] if gaps <= 2 else "no pair"
    else:
        structure = f"four {plural(ranked[0])}" if len(ranks) == 1 else f"three {plural(ranked[1])}"
    groups = suited_groups(cards)
    suited = [groups[suit] for suit in "shdc" if len(groups[suit]) >= 2]
    if not suited:
        suit_text = "rainbow"
    else:
        label = {2: "single-suited", 3: "three of one suit", 4: "four of one suit"}[len(suited[0])]
        if len(suited) == 2:
            label = "double-suited"
        suit_names = ", ".join(SUITS[group[0][1]][0] + "s" for group in suited)
        suit_text = f"{label} ({suit_names})"
    parts = ["-".join(ranked), structure, suit_text]
    suited_aces = [card_text(group[0]) for group in suited if group[0][0] == "A"]
    if suited_aces:
        parts.append("suited ace" + ("s" if len(suited_aces) > 1 else "") + " " + " and ".join(suited_aces))
    elif "A" not in ranks:
        parts.append("no ace")
    return parts


def made_hand(cards, board, post):
    category = post["category"]
    ranks = post["rank_tiebreak"]
    first = ranks[0]
    board_count = Counter(card[0] for card in board)
    if category == "pair":
        if board_count[first] >= 2:
            return f"Board pair only ({plural(first)})"
        pocket = " (pocket pair)" if sum(card[0] == first for card in cards) == 2 else ""
        return f"Pair of {plural(first)}{pocket}"
    if category == "two_pair":
        return f"Two pair ({plural(first)} and {plural(ranks[1])})"
    if category == "trips":
        if board_count[first] >= 3:
            return f"Board trips only ({plural(first)})"
        if sum(card[0] == first for card in cards) >= 2 and board_count[first] == 1:
            return f"Set of {plural(first)}"
        return f"Three {plural(first)}"
    if category in ("flush", "straight_flush"):
        _, _, _, used = best_plo_hand(cards, board)
        suit = SUITS[used[0][1]][0].capitalize()
        if category == "flush":
            return f"{suit} flush ({', '.join(RANK_NAMES[rank] for rank in ranks)})"
    if category in ("straight", "straight_flush"):
        begin = "ace" if first == "5" else RANK_NAMES[RANKS[RANK_VALUE[first] - 6]]
        kind = f"{suit} straight flush" if category == "straight_flush" else "Straight"
        return f"{kind} ({begin} through {RANK_NAMES[first]})"
    if category == "full_house":
        return f"Full house ({plural(first)} over {plural(ranks[1])})"
    if category == "quads":
        return f"Four {plural(first)}"
    return f"{RANK_NAMES[first].capitalize()}-high"


def flush_details(cards, board):
    board_set = set(board)
    board_counts = Counter(card[1] for card in board)
    details = []
    for suit, held in suited_groups(cards).items():
        count = board_counts[suit]
        # With no cards to come, a flush requires three on the board.
        if not held or count < (3 if len(board) == 5 else 2):
            continue
        top_available = next(card for card in reversed(DECK) if card[1] == suit and card not in board_set)
        if count == 2 and len(held) >= 2:
            kind = "nut" if held[0] == top_available else "non-nut"
            details.append(f"{kind} {SUITS[suit][0]} flush draw ({' '.join(map(card_text, held[:2]))})")
        elif len(held) == 1 and held[0] == top_available:
            details.append(f"nut-flush blocker ({card_text(top_available)})")
    return details


def next_card_improvements(cards, board, current):
    """Count unseen cards by best new category, excluding board-only pairing."""
    pocket_pairs = tuple(combinations((CARD_ID[c] for c in cards), 2))
    community = tuple(CARD_ID[c] for c in board)
    known = set(cards).union(board)
    pocket_ranks = {RANK_VALUE[c[0]] for c in cards}
    counts = Counter()
    for card in DECK:
        if card in known:
            continue
        scores = _scores((*community, CARD_ID[card]))
        best = max(_score(a, b, *scores) for a, b in pocket_pairs)
        category = best // UNIT
        if category <= current:
            continue
        if category in (1, 2, 3):
            # For a pair or trips upgrade, the arriving card must match a hole-card rank in the made group.
            # A board pair can still complete a full house when the player holds the cards to make one.
            rank = RANK_VALUE[card[0]]
            made_ranks = _kickers(best)[:2 if category == 2 else 1]
            if rank not in pocket_ranks or rank not in made_ranks:
                continue
        counts[category] += 1
    return counts


def postflop_hand(facts):
    cards, board, post = facts["cards"], facts["board"], facts["postflop_facts"]
    parts = [made_hand(cards, board, post)]
    category = CATEGORIES.index(post["category"])
    if post["nuts_now"]:
        parts.append("The nuts")
    elif category >= CATEGORIES.index("straight"):
        parts.append("Not the nuts")
    next_cards = post["next_card_counts"]
    if next_cards is not None:
        counts = next_card_improvements(cards, board, category)
        if counts:
            outcomes = ", ".join(f"{counts[k]} {'makes' if counts[k] == 1 else 'make'} {label}"
                                 for k, label in DRAW_RESULTS.items() if k in counts)
            parts.append("Next card: " + outcomes)
        if post["nuts_now"]:
            parts.append(f"stays the nuts on {next_cards['retain_nuts']} next cards")
        elif (count := next_cards["to_nuts"]) > 0:
            parts.append(f"{count} nut {'out' if count == 1 else 'outs'}")
    parts.extend(flush_details(cards, board))
    return parts


def facing_size(facts, vector):
    fraction = vector["faced_fraction"]
    if fraction is None:
        return ""
    aggression = next((a["action"] for a in reversed(facts["history"])
                       if a["street"] == facts["street"] and a["action"] in ("bet", "raise")), None)
    if aggression is None:
        return ""
    percentage = f"{fraction:.0%}"
    article = "an" if percentage.startswith("8") or percentage in {"11%", "18%"} else "a"
    return f" facing {article} {percentage} pot {aggression}"


def played(facts, vector):
    action = facts["recorded_hero_action"]
    kind, amount = action["action"], action["paid_bb"]
    if action["all_in"]:
        facing = facing_size(facts, vector) if kind in {"call", "raise"} else ""
        return [f"All-in {bb(amount)}{facing}"]
    if kind == "raise":
        move = f"Raise to {bb(action['raise_to_bb'])}"
        if amount != action["raise_to_bb"]:
            move += f" (adds {bb(amount)})"
        parts = [move]
        if vector["action_fraction"] is not None:
            parts.append(f"{vector['action_fraction']:.0%} of the maximum pot raise")
    elif kind == "bet":
        parts = [f"Bet {bb(amount)}"]
        if vector["action_fraction"] is not None:
            parts.append(f"{vector['action_fraction']:.0%} pot")
    elif kind == "call":
        if facts["street"] == "Preflop" and not vector["preflop_raises"]:
            label = "Overlimp" if any(a["action"] == "call" for a in facts["history"]) else "Limp"
            return [f"{label} {bb(amount)}"]
        parts = [f"Call {bb(amount)}{facing_size(facts, vector)}"]
    else:
        parts = ["Check"]
    return parts


def preflop_price(facts, raises):
    if raises:
        price = "open" if raises == 1 else f"{raises + 1}-bet"
        return f"facing the {price}" if facts["to_call_bb"] else f"{price} already in"
    limps = any(a["action"] == "call" and a["position"] != facts["hero_position"] for a in facts["history"])
    return "facing a limp" if limps else "first in"


def pot_type(raises):
    if not raises:
        return "limped pot"
    return "single-raised pot" if raises == 1 else f"{raises + 1}-bet pot"


def context(facts, vector):
    hero = facts["hero_position"]
    parts = [hero]
    ip = vector["in_position"]
    if facts["street"] != "Preflop" and ip is not None:
        position = "in position" if ip else "out of position"
        if not ip and facts["players_in_pot"] > 2:
            position += " to at least one player"
        parts.append(position)
    raises = vector["preflop_raises"]
    if facts["street"] == "Preflop":
        parts.append(preflop_price(facts, raises))
    else:
        parts.append(pot_type(raises))
    players = facts["players_in_pot"]
    parts.append("Heads-up" if players == 2 else f"{players} players")
    if facts["recorded_hero_action"]["action"] == "call" and vector["pot_odds"] is not None:
        parts.append(f"{vector['pot_odds']:.1%} pot odds")
    if not facts["recorded_hero_action"]["all_in"]:
        stack = next(s["stack_bb"] for s in facts["seats"] if s["position"] == hero)
        effective = {round(min(stack, s["stack_bb"])) for s in facts["seats"]
                     if s["in_hand"] and s["position"] != hero} - {0}
        if effective:
            lower, upper = min(effective), max(effective)
            label = f"Effective stack {lower:,}" if lower == upper else f"Effective stacks {lower:,}–{upper:,}"
            parts.append(f"{label} BB")
    return parts


def judge_rows(facts, vector):
    hand = postflop_hand(facts) if facts["board"] else preflop_hand(facts["cards"])
    return (
        ("Hand", tuple(hand)),
        ("Played", tuple(played(facts, vector))),
        ("Context", tuple(context(facts, vector))),
    )


def judge_spans(rows):
    """Yield the text shared by the review cards, replay and demo export."""
    for row, (heading, parts) in enumerate((h, p) for h, p in rows if h):
        if row:
            yield "\n", False
        if heading:
            yield heading + "  ", True
        yield " · ".join(part for part in parts if part != "0 nut outs"), False

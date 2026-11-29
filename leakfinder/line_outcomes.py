"""Decision-time chip results and locked-pot showdown equity for PLO4."""

from functools import lru_cache
from itertools import combinations
from random import Random

from .bet_sizing import MATCH_LABELS, action_fraction, bet_size_key
from .engine import band, replay
from .importers import STREETS
from .river_holdings import CARD_ID, DECK, PRIMES, UNIT, _five_ranks
from .statistics import settled_chips


def payouts(hand, events, net):
    """Replace only contested layers whose betting has closed before the river."""
    if len(hand.survivors) < 2:
        return {}
    all_events = [e for street in STREETS for e in events[street]]
    allins = {e.player: e.street for e in all_events if e.allin and e.street != "River"}
    # A short forced post can itself exhaust a stack.
    first = all_events[0]
    allins.update({n: "Preflop" for n in first.live if first.remaining[n] == 0})
    if not allins:
        return {}
    paid = {n: hand.awards.get(n, 0) - v for n, v in net.items()}
    total = sum(paid.values())
    card_sets = {}
    previous = 0
    adjustments = {}
    for cap in sorted(set(paid.values()) - {0}):
        contributors = {n for n, amount in paid.items() if amount >= cap}
        names = tuple(sorted(contributors & hand.survivors))
        chips = (cap - previous) * len(contributors) * (total - hand.fees) / total
        previous = cap
        if len(names) < 2 or any(len(hand.cards.get(n, ())) != 4 for n in names):
            continue
        # The last all-in can be an overbet with a refund. Count the street
        # when this layer was fully matched, including any later eligible fold.
        if not any(n in allins for n in names):
            continue
        lock = max(
            (STREETS.index(allins[n]) for n in names if n in allins and paid[n] >= cap),
            default=0,
        )
        for e in all_events:
            before = hand.stacks[e.player] - e.remaining[e.player]
            if (
                e.player in contributors
                and before < cap <= before + e.amount
                or e.action == "fold"
                and e.player in contributors
            ):
                lock = max(lock, STREETS.index(e.street))
        for street in (s for s in STREETS if events[s] and s != "River"):
            point = max(lock, STREETS.index(street))
            if STREETS[point] == "River":
                continue
            for st in (STREETS[point], "River"):
                key = names, st
                if key not in card_sets:
                    card_sets[key] = equity(hand, names, st)
            expected, actual = (
                card_sets[names, STREETS[point]],
                card_sets[names, "River"],
            )
            for n in names:
                key = street, n
                adjustments[key] = (
                    adjustments.get(key, 0) + (expected[n] - actual[n]) * chips
                )
    return adjustments


def equity(hand, names, street):
    board = tuple(hand.boards.get(street, ()))
    dead = {card for cards in hand.cards.values() for card in cards}
    remaining = tuple(c for c in DECK if c not in dead and c not in board)
    result = dict.fromkeys(names, 0.0)
    pockets = {n: tuple(CARD_ID[c] for c in hand.cards[n]) for n in names}
    known = tuple(CARD_ID[c] for c in board)
    deck = [CARD_ID[c] for c in remaining]
    if not known:
        rng = Random(hand.room + "/" + hand.number)
        runouts = (rng.sample(deck, 5) for _ in range(512))
    else:
        runouts = combinations(deck, 5 - len(known))
    five = _five_ranks()
    pairs = {
        n: [
            (PRIMES[a // 4] * PRIMES[b // 4], a % 4 if a % 4 == b % 4 else -1)
            for a, b in combinations(cards, 2)
        ]
        for n, cards in pockets.items()
    }

    @lru_cache(None)
    def triple(a, b, c):
        product = PRIMES[a // 4] * PRIMES[b // 4] * PRIMES[c // 4]
        suit = a % 4 if a % 4 == b % 4 == c % 4 else -2
        scores = []
        for pp in pairs.values():
            best = 0
            for k, s in pp:
                score = five[k * product]
                if s == suit:
                    score += (4 if score // UNIT == 4 else 5) * UNIT
                best = max(best, score)
            scores.append(best)
        return scores

    count = 0
    for extra in runouts:
        scores = dict(
            zip(
                pockets,
                map(
                    max,
                    zip(
                        *(triple(*t) for t in combinations(sorted((*known, *extra)), 3))
                    ),
                ),
            )
        )
        high = max(scores.values())
        winners = [n for n in names if scores[n] == high]
        for n in winners:
            result[n] += 1 / len(winners)
        count += 1
    return {n: share / count for n, share in result.items()}


def decision_rows(hand):
    _, events = replay(hand, metrics=False)
    net = settled_chips(hand)
    adjust = payouts(hand, events, net) if net else {}
    limped = False
    raises = 0
    ante = sum(t.amount for t in hand.tokens if t.kind == "posts_ante")
    for street in STREETS:
        aggressor = ""
        faced_size = ""
        kind = ""
        for e in events[street]:
            player = e.player
            pot_type = ("Unraised", "Single-raised", "3-bet", "4-bet+")[min(raises, 3)]
            faced = (
                kind + " " + faced_size
                if e.owed and kind
                else ("Blind price" if e.owed else "No bet")
            )
            if street == "Preflop" and not raises and limped:
                faced = "Limped"
            line = (
                street,
                hand.pos[player],
                pot_type,
                "HU" if len(e.live) == 2 else "Multiway",
                faced,
                e.action,
            )
            others = [n for n in e.live if n != player]
            depth = min(
                e.remaining[player],
                e.remaining[aggressor]
                if e.owed and aggressor
                else max(e.remaining[n] for n in others),
            )
            context = (
                hand.room,
                hand.currency,
                hand.sb,
                hand.bb,
                ante,
                len(hand.seats),
                hand.pos.get(aggressor, "")
                if e.owed
                else hand.pos[others[0]]
                if len(others) == 1
                else "",
                band(depth / hand.bb, (40, 80, 150)),
            )
            value = None
            if net:
                before = hand.stacks[player] - e.remaining[player]
                value = (
                    net[player] + before + adjust.get((street, player), 0)
                ) / hand.bb
            if e.action == "fold" and net:
                value = 0.0
            yield player, e.ref, line, context, value
            if street == "Preflop" and e.action == "call" and not raises:
                limped = True
            if e.action in {"bet", "raise"}:
                aggressor, kind = player, e.action.title()
                faced_size = MATCH_LABELS[bet_size_key(action_fraction(e))]
                if street == "Preflop":
                    raises += 1

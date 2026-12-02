import unittest
from dataclasses import replace
from itertools import combinations
from types import SimpleNamespace

from leakfinder.replay_view import ReplayAction, ReplaySeat, ReplaySnapshot
from leakfinder.critique import action_critique
from leakfinder.sb_reference import fold_weights, hand_key
from leakfinder.strategy_guide import advice_at


def unopened():
    positions = ("UTG", "HJ", "CO", "BTN", "SB", "BB")
    seats = tuple(
        ReplaySeat(i, p, p, 200 - c, i >= 4, False, i == 4, i == 3, c)
        for i, (p, c) in enumerate(zip(positions, (0, 0, 0, 0, 1, 2)))
    )
    steps = tuple(
        ReplayAction("Preflop", p, action, n, str(i), None, False)
        for i, (p, action, n) in enumerate(
            [("SB", "posts_sb", 1), ("BB", "posts_bb", 2)]
            + [(p, "fold", 0) for p in positions[:4]]
        )
    )
    return ReplaySnapshot(
        "iPoker",
        "1",
        "7",
        "Preflop",
        "SB",
        ("9s", "7c", "4h", "2d"),
        (),
        seats,
        steps,
        3,
        1,
        1,
        2,
        "EUR",
        "dealt",
        True,
        sb=1,
    )


class ReferenceTests(unittest.TestCase):
    def test_classes_cover_every_exact_plo4_holding(self):
        deck = [r + s for r in "23456789TJQKA" for s in "cdhs"]
        keys = {hand_key(hand) for hand in combinations(deck, 4)}
        self.assertEqual(len(keys), 16432)
        self.assertEqual(keys, set(fold_weights()))

    def test_pokerdata_class_is_only_a_source_record_for_9875(self):
        cards = ("9h", "8h", "7c", "5d")
        key = hand_key(cards)
        self.assertEqual(key, "5/7/89")
        self.assertEqual(fold_weights()[key], 1.0)
        for room in ("iPoker", "CoinPoker"):
            snap = replace(unopened(), hero_cards=cards, room=room)
            advice = advice_at(snap)
            self.assertNotIn("solver", advice.title.lower())
            self.assertNotIn("100.0%", advice.why)
            for action in ("call", "raise"):
                critique = action_critique(snap, SimpleNamespace(action=action, amount=1), advice)
                self.assertTrue(critique is None or critique.rule != "sb_fold_reference")

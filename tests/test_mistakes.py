import unittest
from dataclasses import replace
from types import SimpleNamespace

from leakfinder.mistakes import Flag, MistakeIndex, decision_group, deduplicate, recurring
from leakfinder.review_queue import ReviewItem
from leakfinder.ui import style_sentences


class MistakeTests(unittest.TestCase):
    def test_cheap_model_entries_are_filtered_before_selecting_one_flag_per_hand(self):
        row = ReviewItem(1, "iPoker", "1", "Hero", "distilled-sol-a2",
                         "Preflop", "Action 8", "call", "Likely mistake", "", "", "Critique")
        entries = (
            ("BTN", ("5s", "4d", "3h", "3c"), ("call",), False),
            ("BTN", ("4s", "4c", "2s", "2c"), ("raise",), False),
            ("CO", ("7s", "6s", "5d", "5h"), ("raise",), False),
            ("CO", ("9h", "8h", "7c", "5d"), (), False),
            ("SB", ("6s", "6c", "4h", "4d"), ("raise",), True),
            ("CO", ("5s", "5c", "4h", "2d"), ("call",), True),
            ("BTN", ("4s", "4c", "2s", "2c"), ("raise", "raise"), True),
        )
        flags = []
        expected = []
        for n, (position, cards, actions, visible) in enumerate(entries, 1):
            snap = SimpleNamespace(street="Preflop", hero_cards=cards, history=[
                SimpleNamespace(street="Preflop", action=action) for action in actions
            ])
            item = replace(row, hand=n, number=str(n), cards=cards, position=position)
            flag = Flag(item, decision_group(snap, "call"), 5, "2026-01", "session")
            flags.append(flag)
            if visible:
                expected.append(flag)

        late = replace(flags[0], item=replace(flags[0].item, street="River", ref="Action 20"),
                       group="River call in a limped pot with one pair", bb=30)
        rule = replace(flags[1], item=replace(flags[1].item, node="preflop_weak_cold_call", suggested="Fold"))
        retired = replace(flags[3], item=replace(flags[3].item, node="sb_fold_reference"))
        index = MistakeIndex((late, rule, retired, *flags), {}, {"iPoker": {"2026-01": 10}}, {"iPoker": 10}, {})
        self.assertEqual(index.select("Both", "All hands", "All streets"), ((late, rule, *expected), 10))
        self.assertEqual(index.monthly("Both"), [("2026-01", 10, 50.0)])

    def test_deduplication_keeps_the_alternative_and_retains_separate_decisions(self):
        judge = ReviewItem(5, "iPoker", "20", "Hero", "distilled-sol-a2",
                           "Flop", "Action 3", "call", "Likely mistake", "", "", "Critique")
        rule = replace(judge, node="flop_raise_call_no_draw", suggested="Fold")
        later = replace(judge, ref="Action 8")
        self.assertEqual(deduplicate((judge, rule, later)), (rule, later))
        self.assertEqual(deduplicate((rule, judge, later)), (rule, later))

    def test_recurring_requires_both_thresholds_and_sorts_examples_by_bb(self):
        row = ReviewItem(1, "CoinPoker", "1", "Hero", "distilled-sol-a2",
                         "Preflop", "Action 1", "call", "Likely mistake", "", "", "Critique")
        group = "Preflop call vs an open without an ace"
        flags = tuple(Flag(replace(row, hand=i), group, i, "2026-01", str(i % 3))
                      for i in range(10))
        self.assertFalse(recurring(flags[:9]))
        self.assertFalse(recurring(replace(f, session=str(i % 2)) for i, f in enumerate(flags)))
        entry, = recurring(flags)
        self.assertEqual(entry.name, group)
        self.assertEqual([f.bb for f in entry.flags], list(range(9, -1, -1)))

    def test_mistakes_keeps_the_first_flag_from_either_source_and_sorts_by_its_bb(self):
        row = ReviewItem(1, "CoinPoker", "1", "Hero", "distilled-sol-a2",
                         "Preflop", "Line 9", "call", "Likely mistake", "", "", "Critique")
        first = Flag(row, "Preflop call", 4, "2026-01", "session")
        river = replace(first, item=replace(row, street="River", ref="Line 32",
                                            node="river_call_large_raise", suggested="Fold"), bb=95)
        turn = replace(first, item=replace(row, hand=2, number="2", street="Turn", ref="Line 23"), bb=25)
        index = MistakeIndex((river, turn, first), {}, {}, {"CoinPoker": 2}, {})
        self.assertEqual(index.select("Both", "All hands", "All streets"), ((turn, first), 2))
        self.assertEqual(index.select("Both", "All hands", "Turn"), ((turn,), 2))
        self.assertEqual(index.select("Both", "All hands", "River"), ((), 2))

    def test_monthly_rate_counts_flags_once_and_includes_months_without_flags(self):
        row = ReviewItem(1, "iPoker", "1", "Hero", "weak_flop_call",
                         "Flop", "Action 9", "call", "Weak flop call", "", "", "Critique", suggested="Fold")
        first = Flag(row, "Flop call", 6, "2026-01", "2026-01-01 20:00:00 · iPoker")
        second = replace(first, item=replace(row, ref="Action 12", node="distilled-sol-a2", suggested=""), bb=10)
        index = MistakeIndex(
            (second, first), {"iPoker": {first.session: 40}}, {"iPoker": {"2026-01": 40, "2026-02": 60}},
            {"iPoker": 100}, {"iPoker": 100},
        )
        self.assertEqual(index.monthly("Both"), [("2026-02", 60, 0), ("2026-01", 40, 2.5)])
        self.assertEqual(index.select("Both", "Previous session", "All streets"), ((), 0))
        self.assertEqual(index.select("Both", "2026-01", "All streets"), ((first,), 40))

    def test_recurring_and_monthly_count_the_same_first_flags_as_mistakes(self):
        row = ReviewItem(1, "iPoker", "1", "Hero", "distilled-sol-a2",
                         "Preflop", "Action 4", "call", "Likely mistake", "", "", "Critique")
        first = tuple(Flag(replace(row, hand=i, number=str(i)), "Preflop call", i, "2026-01", f"session-{i % 3}")
                      for i in range(10, 0, -1))
        later = tuple(replace(f, item=replace(f.item, street="River", ref="Action 19"),
                              group="River call", bb=f.bb + 100) for f in first)
        sessions = {"iPoker": {"session-0": 12, "session-1": 15, "session-2": 13}}
        index = MistakeIndex(later + first, sessions, {"iPoker": {"2026-01": 40}}, {"iPoker": 40}, {})

        cards, hands = index.select("Both", "Last 5 sessions", "All streets")
        group, = recurring(cards)
        self.assertEqual(group.name, "Preflop call")
        self.assertEqual(group.flags, cards)
        self.assertEqual(cards, first)
        self.assertEqual(index.monthly("Both"), [("2026-01", hands, 100 * len(cards) / hands)])

    def test_style_report_shows_only_clear_differences_in_plain_english(self):
        clear = SimpleNamespace(node="OPEN", status="Supported", gap=-.054,
                                counts=(235, 1000, 289, 1000), expected=.289)
        uncertain = SimpleNamespace(node="THREEBET", status="Exploratory")
        self.assertEqual(tuple(style_sentences([uncertain, clear])), (
            "You open-raise less often than the pool. 23.5% for you and 28.9% for the pool.",
        ))

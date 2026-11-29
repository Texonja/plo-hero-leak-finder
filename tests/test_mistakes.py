import unittest
from dataclasses import replace
from types import SimpleNamespace

from leakfinder.mistakes import Flag, MistakeIndex, deduplicate, recurring
from leakfinder.review_queue import ReviewItem
from leakfinder.ui import style_sentences


class MistakeTests(unittest.TestCase):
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

    def test_monthly_rate_counts_flags_once_and_includes_months_without_flags(self):
        row = ReviewItem(1, "iPoker", "1", "Hero", "distilled-sol-a2",
                         "Flop", "Action 1", "call", "Likely mistake", "", "", "Critique")
        first = Flag(row, "Flop call", 10, "2026-01", "2026-01-01 20:00:00 · iPoker")
        second = replace(first, item=replace(row, ref="Action 2"), bb=6)
        index = MistakeIndex(
            (first, second), {"iPoker": {first.session: 40}}, {"iPoker": {"2026-01": 40, "2026-02": 60}},
            {"iPoker": 100}, {"iPoker": 100},
        )
        self.assertEqual(index.monthly("Both"), [("2026-02", 60, 0), ("2026-01", 40, 5)])
        self.assertEqual(index.select("Both", "Previous session", "All streets"), ((), 0))
        self.assertEqual(index.select("Both", "2026-01", "All streets"), ((first, second), 40))

    def test_style_report_shows_only_clear_differences_in_plain_english(self):
        clear = SimpleNamespace(node="OPEN", status="Supported", gap=-.054,
                                counts=(235, 1000, 289, 1000), expected=.289)
        uncertain = SimpleNamespace(node="THREEBET", status="Exploratory")
        self.assertEqual(tuple(style_sentences([uncertain, clear])), (
            "You open-raise less often than the pool. 23.5% for you and 28.9% for the pool.",
        ))

"""Portable tests for the offline decision judge."""
from copy import deepcopy
import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from types import SimpleNamespace
import unittest

from leakfinder.distill_features import features, line_facts
from leakfinder.distill_inference import evaluate, is_error
from leakfinder.distill_explanation import judge_rows, judge_spans, postflop_hand, pot_type, preflop_hand
from leakfinder.distill_facts import card_facts
from leakfinder.distill_metrics import validation_sentence
from leakfinder.distill_runtime import DATA, distilled_critique
from leakfinder.distill_runtime import ReviewModel


def decision():
    return {
        "street": "Flop", "hero_position": "BTN", "cards": ["Ad", "Kh", "9c", "7c"],
        "board": ["Qc", "4h", "4s"],
        "seats": [{"position": p, "in_hand": p != "SB", "all_in": False, "stack_bb": 60.}
                  for p in ("SB", "BB", "BTN")],
        "history": [
            {"street": "Preflop", "position": "SB", "action": "posts_sb", "paid_bb": .5},
            {"street": "Preflop", "position": "BB", "action": "posts_bb", "paid_bb": 1.},
            {"street": "Preflop", "position": "BTN", "action": "raise", "paid_bb": 3.5},
            {"street": "Preflop", "position": "SB", "action": "fold", "paid_bb": 0},
            {"street": "Preflop", "position": "BB", "action": "call", "paid_bb": 2.5},
            {"street": "Flop", "position": "BB", "action": "bet", "paid_bb": 4.5},
        ],
        "recorded_hero_action": {"action": "call", "paid_bb": 4.5, "raise_to_bb": None, "all_in": False},
        "pot_bb": 12., "to_call_bb": 4.5, "pot_odds_equity_fraction_before_fees": 4.5/16.5,
        "players_in_pot": 2, "spr_at_start_of_street_by_opponent": {"BB": 10.},
        "postflop_facts": {"category": "pair", "nuts_now": False, "board_paired": True,
                           "board_suit_counts": {"s": 1, "h": 1, "c": 1},
                           "possible_straight_high_ranks": [], "nut_flush_cards_held_by_suit": {},
                           "nut_straight_cards_held": [], "top_straight_pairs_without_hero_removal": 0},
    }


class DistilledRuntimeTest(unittest.TestCase):
    def test_portable_tree_matches_reference_logit_and_threshold(self):
        tree = {"value": 0., "feature": 0, "cut": 2.5, "missing_left": True,
                "left": {"value": .3}, "right": {"value": -.6}}
        source = {"features": ["players"], "bias": -.2, "trees": [tree], "threshold": .5}
        parsed = json.loads(json.dumps(source))
        for players, logit in [(None, .1), (2., .1), (3., -.8)]:
            facts = {"players": players, "action": 1}
            expected = 1 / (1 + math.exp(-logit))
            self.assertAlmostEqual(evaluate(parsed, facts)[0], expected)
            self.assertEqual(is_error(parsed, facts), expected > .5)
        facts = {"players": 2., "action": 1}
        parsed["threshold"] = evaluate(parsed, facts)[0]
        self.assertFalse(is_error(parsed, facts))

    def test_features_only_use_visible_prefix(self):
        facts = decision()
        changed = deepcopy(facts)
        changed["turn_card"] = "5h"
        changed["river_card"] = "5s"
        changed["results"] = {"received_bb": 22.0}
        changed["opponents_cards"] = ["Qd", "4d", "6d", "6c"]
        changed["sol_reason"] = "Injected after-the-fact judgment"
        changed["hand_number"] = "8121347812"
        changed["seats"][0]["nickname"] = "Test Identity"
        self.assertEqual(features(facts), features(changed))
        self.assertEqual(features(facts, enriched=True), features(changed, enriched=True))
        line = line_facts(facts)
        self.assertEqual(line["streets"]["Preflop"]["aggressor"], "BTN")
        self.assertEqual(line["streets"]["Preflop"]["raises"], 1)
        self.assertEqual(line["streets"]["Flop"]["players_at_start"], 2)
        self.assertEqual(line["streets"]["Flop"]["bets"], 1)
        self.assertEqual(line["facing_fraction"], .6)
        self.assertTrue(line["in_position"])
        self.assertNotIn("Turn", line["streets"])

    def test_folds_skip_model_and_explanations(self):
        self.assertIsNone(distilled_critique(SimpleNamespace(action="fold"), object()))


    def test_preflop_describes_ranks_connectivity_pairs_and_suits(self):
        for cards, expected in (
            (["6d", "7c", "9h", "8s"], ["9-8-7-6", "rundown", "rainbow", "no ace"]),
            (["5d", "7c", "9h", "8h"], ["9-8-7-5", "one-gap rundown", "single-suited (hearts)", "no ace"]),
            (["5d", "7c", "9h", "6s"], ["9-7-6-5", "one-gap rundown", "rainbow", "no ace"]),
            (["4d", "7c", "9h", "6s"], ["9-7-6-4", "two-gap rundown", "rainbow", "no ace"]),
            (["5h", "7s", "5d", "6s"], ["7-6-5-5", "paired rundown (pair of fives)", "single-suited (spades)", "no ace"]),
            (["3h", "5s", "3d", "4s"], ["5-4-3-3", "paired rundown (pair of threes)", "single-suited (spades)", "no ace"]),
            (["5h", "8s", "5d", "7s"], ["8-7-5-5", "paired one-gap rundown (pair of fives)", "single-suited (spades)", "no ace"]),
            (["2c", "4s", "2s", "4c"], ["4-4-2-2", "double-paired", "double-suited (spades, clubs)", "no ace"]),
            (["Ks", "Kd", "8c", "4h"], ["K-K-8-4", "pair of kings", "rainbow", "no ace"]),
            (["Js", "Jd", "5c", "5h"], ["J-J-5-5", "double-paired", "rainbow", "no ace"]),
            (["Kc", "Ad", "6c", "5d"], ["A-K-6-5", "no pair", "double-suited (diamonds, clubs)", "suited ace A♦"]),
            (["As", "2h", "3c", "4d"], ["A-4-3-2", "rundown", "rainbow"]),
            (["As", "2h", "2c", "3d"], ["A-3-2-2", "paired rundown (pair of twos)", "rainbow"]),
            (["As", "Kh", "Qc", "Jd"], ["A-K-Q-J", "rundown", "rainbow"]),
            (["As", "Kh", "3c", "2d"], ["A-K-3-2", "no pair", "rainbow"]),
        ):
            with self.subTest(cards=cards):
                self.assertEqual(preflop_hand(cards), expected)

    def test_preflop_pair_of_aces_takes_priority_over_rundown(self):
        for cards, expected in (
            (["As", "Ah", "3c", "2d"], ["A-A-3-2", "pair of aces", "rainbow"]),
            (["As", "Ah", "Kc", "Qd"], ["A-A-K-Q", "pair of aces", "rainbow"]),
            (["As", "Ah", "Ks", "Kh"], ["A-A-K-K", "double-paired", "double-suited (spades, hearts)", "suited aces A♠ and A♥"]),
        ):
            with self.subTest(cards=cards):
                self.assertEqual(preflop_hand(cards), expected)

    def test_postflop_draws_have_ranked_outs_and_suited_cards(self):
        for cards, board, expected in (
            (["Kc", "Qc", "Jd", "Th"], ["8c", "8d", "9d"],
             ("Board pair only (eights)", "Next card: 3 make two pair, 13 make a straight")),
            (["6d", "Ks", "7s", "8d"], ["Ad", "Kh", "Qd"],
             ("Pair of kings", "non-nut diamond flush draw (8♦ 6♦)")),
            (["Kd", "8d", "7s", "6s"], ["Ad", "Qc", "Jd"],
             ("nut diamond flush draw (K♦ 8♦)",)),
            (["Kh", "Qc", "9s", "6d"], ["As", "Tc", "4h", "Ts"],
             ("Board pair only (tens)",)),
            (["8s", "8d", "Ac", "Kc"], ["8h", "5c", "2d"],
             ("Set of eights", "Next card: 6 make a full house, 1 makes quads")),
        ):
            with self.subTest(cards=cards, board=board):
                facts = {"cards": cards, "board": board, "postflop_facts": card_facts(cards, board)}
                parts = postflop_hand(facts)
                self.assertNotIn("0 nut outs", parts)
                for label in expected:
                    self.assertIn(label, parts)

    def test_single_suited_card_is_a_blocker_without_a_flush_draw(self):
        cards, board = ["As", "Kd", "Qh", "9c"], ["6s", "2s", "4s"]
        facts = {"cards": cards, "board": board, "postflop_facts": card_facts(cards, board)}
        parts = postflop_hand(facts)
        self.assertIn("Ace-high", parts)
        self.assertIn("nut-flush blocker (A♠)", parts)
        self.assertFalse(any("flush draw" in part for part in parts))

    def test_call_shows_bet_size_against_the_pot_before_that_bet(self):
        facts = decision()
        facts["postflop_facts"] = card_facts(facts["cards"], facts["board"])
        facts["history"].insert(0, {"street": "Preflop", "position": "UTG", "action": "posts_ante", "paid_bb": .5})
        facts["history"][-1]["paid_bb"] = 6.
        facts["history"].append({"street": "Flop", "position": "UTG", "action": "call", "paid_bb": 6.})
        facts["recorded_hero_action"]["paid_bb"] = 6.
        facts.update(pot_bb=20., to_call_bb=6., pot_odds_equity_fraction_before_fees=6/26, players_in_pot=3)
        rows = dict(judge_rows(facts, features(facts, enriched=True)))
        self.assertEqual(rows["Played"], ("Call 6 BB facing a 75% pot bet",))
        self.assertIn("single-raised pot", rows["Context"])
        self.assertIn("3 players", rows["Context"])

    def test_first_in_call_is_displayed_as_limp(self):
        facts = decision()
        facts.update(street="Preflop", board=[], postflop_facts=None, pot_bb=1.5, to_call_bb=1.)
        facts["history"] = facts["history"][:2]
        facts["recorded_hero_action"]["paid_bb"] = 1.
        rows = dict(judge_rows(facts, features(facts, enriched=True)))
        self.assertEqual(rows["Played"], ("Limp 1 BB",))
        self.assertIn("first in", rows["Context"])

    def test_raise_shows_fraction_of_maximum_and_context_names_pot_type(self):
        facts = decision()
        facts.update(street="Preflop", board=[], postflop_facts=None, pot_bb=12., to_call_bb=4.)
        facts["history"] = facts["history"][:4] + [
            {"street": "Preflop", "position": "BB", "action": "raise", "paid_bb": 6.5},
        ]
        facts["recorded_hero_action"] = {"action": "raise", "paid_bb": 20.,
                                         "raise_to_bb": 23.5, "all_in": False}
        rows = dict(judge_rows(facts, features(facts, enriched=True)))
        self.assertIn("100% of the maximum pot raise", rows["Played"])
        self.assertIn("facing the 3-bet", rows["Context"])
        self.assertEqual([pot_type(n) for n in range(4)],
                         ["limped pot", "single-raised pot", "3-bet pot", "4-bet pot"])

    def test_nuts_label_requires_the_best_hand_or_at_least_a_straight(self):
        for cards, board, category, label in (
            (["Qc", "Qd", "As", "Ks"], ["Qh", "6h", "2h"], "trips", None),
            (["8s", "8d", "Ac", "Kc"], ["8h", "5c", "2d"], "trips", "The nuts"),
            (["Ks", "Ad", "Td", "6c"], ["Kc", "8h", "5h"], "pair", None),
            (["As", "Ks", "6d", "7h"], ["Qs", "8s", "2s"], "flush", "The nuts"),
            (["As", "Ks", "6d", "7h"], ["Qs", "8s", "2s", "8h"], "flush", "Not the nuts"),
            (["5s", "6s", "Ad", "Kh"], ["7c", "8h", "9d"], "straight", "Not the nuts"),
        ):
            with self.subTest(category=category, label=label):
                post = card_facts(cards, board)
                self.assertEqual(post["category"], category)
                parts = postflop_hand({"cards": cards, "board": board, "postflop_facts": post})
                self.assertEqual([s for s in parts if s in ("The nuts", "Not the nuts")],
                                 [label] if label else [])

    def test_all_in_call_and_raise_show_the_faced_bet_but_no_raise_fraction_or_stack(self):
        facts = decision()
        facts["postflop_facts"] = card_facts(facts["cards"], facts["board"])
        facts["history"][-1]["paid_bb"] = 6.3
        facts.update(pot_bb=13.8, to_call_bb=6.3, pot_odds_equity_fraction_before_fees=.3134)
        for kind, paid, after in (("call", 6.3, None), ("raise", 12.6, 12.6)):
            with self.subTest(kind=kind):
                facts["recorded_hero_action"] = {
                    "action": kind, "paid_bb": paid, "raise_to_bb": after, "all_in": True,
                }
                rows = dict(judge_rows(facts, features(facts, enriched=True)))
                self.assertEqual(rows["Played"], (f"All-in {paid} BB facing an 84% pot bet",))
                self.assertFalse(any("Effective stack" in s for s in rows["Context"]))
        facts["recorded_hero_action"].update(action="call", paid_bb=6.3, all_in=False)
        facts["seats"][1].update(stack_bb=0., all_in=True)
        rows = dict(judge_rows(facts, features(facts, enriched=True)))
        self.assertFalse(any("Effective stack" in s for s in rows["Context"]))

    def test_preflop_context_skips_position_comment_and_rounds_effective_stacks(self):
        facts = decision()
        facts.update(street="Preflop", board=[], postflop_facts=None, players_in_pot=3)
        for seat, stack in zip(facts["seats"], (96.2, 99.8, 120.25), strict=True):
            seat.update(stack_bb=stack, in_hand=True)
        vector = features(facts, enriched=True)
        vector["in_position"] = False
        rows = dict(judge_rows(facts, vector))
        self.assertIn("Effective stacks 96–100 BB", rows["Context"])
        self.assertFalse(any("out of position" in s for s in rows["Context"]))

    def test_tree_contributions_remain_available_only_in_diagnostics(self):
        facts = decision()
        facts["postflop_facts"] = card_facts(facts["cards"], facts["board"])
        leaf = {"value": 0., "feature": 0, "cut": 2.5, "missing_left": True,
                "left": {"value": .3}, "right": {"value": -.6}}
        source = {"format": 1, "feature_version": "plo4-distilled-prefix-v1", "threshold": .5,
                  "features": ["players"], "bias": 2., "trees": [leaf],
                  "permanent_test": {"triggers": 848, "errors": 601, "unclear": 247, "okay": 0}}
        model = ReviewModel(source)
        score, contributions = model.diagnostics(facts)
        self.assertEqual(score, model.score(facts))
        self.assertEqual(contributions, [("players", .3)])
        flag = model.judgment(facts)
        self.assertNotIn("What drove the flag", flag.reason)
        self.assertEqual([text.strip() for text, bold in judge_spans(flag.judge_rows) if bold],
                         ["Hand", "Played", "Context"])

    def test_flag_works_without_a_reason_library(self):
        facts = decision()
        facts["postflop_facts"] = card_facts(facts["cards"], facts["board"])
        source = {"format": 1, "feature_version": "plo4-distilled-prefix-v1", "threshold": .5,
                  "features": ["players"], "bias": 2., "trees": [],
                  "permanent_test": {"triggers": 848, "errors": 601, "unclear": 247, "okay": 0}}
        model = ReviewModel(source)
        self.assertGreater(model.score(facts), .5)
        flag = model.judgment(facts)
        self.assertEqual(flag.title, "LIKELY MISTAKE · DECISION JUDGE")
        self.assertEqual(flag.alternative, "")
        self.assertNotIn("What drove the flag", dict(flag.judge_rows))
        self.assertEqual(flag.reason, "".join(text for text, _ in judge_spans(flag.judge_rows)))
        self.assertEqual(tuple(name for name, _ in flag.judge_rows), ("Hand", "Played", "Context"))
        self.assertFalse((DATA / "reasons.json").exists())

    def test_validation_sentence_accounts_for_every_flag(self):
        sentence = validation_sentence({"triggers": 848, "errors": 601, "unclear": 247, "okay": 0})
        self.assertEqual(sentence, "Test set: Sol confirmed 601 of 848 flags, 247 unclear, none judged correct.")

    def test_judge_display_and_readme_use_english(self):
        app = DATA.parent
        files = ("distill_explanation.py", "distill_metrics.py", "distill_runtime.py", "home.py", "table_ui.py")
        readme = app.parent / "README.md"
        methodology = app.parent / "docs" / "METHODOLOGY.md"
        self.assertIn("](docs/METHODOLOGY.md)", readme.read_text(encoding="utf-8"))
        english = [app / name for name in files] + [readme, methodology]
        forbidden = re.compile(r"[čćšžđ]|"
                               r"\b(nezavisnom|grešaka|nejasne|ocenio|potvrdio|ruci|sudija|potez|prag)\b", re.I)
        for filename in english:
            with self.subTest(file=filename.name):
                text = filename.read_text(encoding="utf-8")
                self.assertIsNone(forbidden.search(text))
                self.assertNotIn("reasons.json", text)

    def test_hero_demo_draws_judge_cards_in_the_combined_mistakes_list(self):
        import gc
        from leakfinder.ui import Workspace
        from leakfinder.review_queue import REVIEW_PAGE_SIZE

        gc.collect()
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        root.withdraw()
        root.geometry("760x700")
        self.addCleanup(root.destroy)
        within = TemporaryDirectory()
        self.addCleanup(within.cleanup)
        errors = []
        root.report_callback_exception = lambda kind, error, trace: errors.append(str(error))
        app = Workspace(root, Path(within.name) / "mine.sqlite3", start_demo=True)
        self.addCleanup(app.close)
        end = time.monotonic() + 40
        while (app.busy or app.home.current is None) and time.monotonic() < end:
            root.update()
            time.sleep(.01)
        self.assertFalse(app.busy, app.status.get())
        app.scope.set("All hands")
        app.paint_review()
        flags, hands, _ = app.home.current
        self.assertEqual(hands, 644)
        self.assertTrue(any(f.item.judge_rows for f in flags))
        root.update()
        self.assertEqual(errors, [])
        for i, flag in enumerate(flags):
            if i and i % REVIEW_PAGE_SIZE == 0:
                app.home.following.invoke()
            item = flag.item
            frame = app.home.rows.winfo_children()[i % REVIEW_PAGE_SIZE]
            if not item.judge_rows:
                continue
            body = next(child for child in frame.winfo_children() if isinstance(child, tk.Text))
            body.event_generate("<Configure>", width=body.winfo_width(), height=body.winfo_height())
            expected = "".join(text for text, _ in judge_spans(item.judge_rows))
            self.assertEqual(body.get("1.0", "end-1c"), expected)
            ranges = body.tag_ranges("judge_bold")
            bold = [body.get(start, end).strip() for start, end in zip(ranges[::2], ranges[1::2], strict=True)]
            self.assertEqual(bold, ["Hand", "Played", "Context"])
            text = body.get("1.0", "end-1c")
            self.assertNotIn("What drove the flag", text)
            self.assertNotIn("Test set: Sol confirmed", text)
            self.assertNotIn("Model-based assessment", text)
            self.assertNotRegex(text, r"\b[a-z]+(?:_[a-z]+)+\b")
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()

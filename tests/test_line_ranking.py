import random
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from leakfinder import line_ranking as ranking
from leakfinder.demo import SAMPLES
from leakfinder.engine import replay
from leakfinder.importers import coin
from leakfinder.line_index import refresh
from leakfinder.spot_family import CONFIRMATION, family
from leakfinder.line_outcomes import decision_rows, equity, payouts
from leakfinder.river_holdings import DECK
from leakfinder.statistics import settled_chips
from leakfinder.storage import connect, import_file, initialize, set_profile
from leakfinder.vendor.primitives import best_plo_hand
from tests.test_engine import original


def scored(cases, denominator):
    cells, actions, patterns = {}, [], []
    for cid, (spot, sides) in enumerate(cases, 1):
        cells[cid] = spot, family(spot)
        for side, by_action in enumerate(sides):
            values = []
            for action, outcomes in by_action.items():
                actions.append(
                    (cid, side, action, len(outcomes), len(outcomes), sum(outcomes))
                )
                values.extend(outcomes)
            patterns.append(
                (
                    [(cid if side else -cid, 1)],
                    len(values),
                    (sum(values), sum(v * v for v in values)),
                )
            )
    return ranking.estimate(cells, actions, patterns, denominator)


class LineTests(unittest.TestCase):
    def test_injected_loss_ranks_first_and_confirmation_is_predeclared(self):
        cases = []
        for street, loss in (("Flop", -4), ("Turn", 0), ("River", 0)):
            spot = (street, "BB", "3-bet", "HU", "Bet ≤40% pot")
            base = [-1, 1] * 120
            cases.append((spot, ({"call": base}, {"call": [v + loss for v in base]})))
        ranks = scored(cases, 960)
        worst = next(e for e in ranks if not e.broad)
        self.assertEqual(worst.line, cases[0][0])
        self.assertEqual(worst.raw, -100)
        self.assertEqual(worst.status, "Exploratory")
        coarse = next(e for e in ranks if e.broad and e.raw is not None)
        self.assertEqual(coarse.status, "Confirmed")
        self.assertLess(coarse.adjusted[1], 0)

    def test_action_selection_at_equal_spot_ev(self):
        spot = ("River", "BTN", "Single-raised", "HU", "No bet")
        pop = {"bet": [4] * 250 + [0] * 250, "check": [4] * 250 + [0] * 250}
        hero = {"bet": [4] * 450 + [0] * 50, "check": [4] * 50 + [0] * 450}
        result = scored([(spot, (pop, hero))], 1000)
        e = next(r for r in result if r.broad and r.matched)
        self.assertAlmostEqual(e.raw, 0)
        self.assertEqual(e.status, "Exploratory")
        by_action = {a.name: a for a in e.actions}
        self.assertAlmostEqual(by_action["bet"].bb100, 80)
        self.assertAlmostEqual(by_action["check"].bb100, -80)
        # Previous within-check comparison, even with the old full multiplicity penalty.
        from statistics import variance

        se = (variance(hero["check"]) / 500 + variance(pop["check"]) / 500) ** 0.5
        self.assertLess(
            by_action["check"].hero_mean - by_action["check"].pool_mean + 4 * se, 0
        )

    def test_folding_positive_calls_is_detected(self):
        spot = ("River", "BB", "3-bet", "HU", "Bet ≤40% pot")
        e = next(
            e
            for e in scored(
                [(spot, ({"call": [2] * 600}, {"fold": [0] * 300, "call": [2] * 300}))],
                600,
            )
            if e.broad and e.matched
        )
        self.assertEqual(e.raw, -100)
        self.assertEqual(e.status, "Confirmed")
        fold = next(a for a in e.actions if a.name == "fold")
        self.assertEqual(fold.bb100, 0)
        self.assertIsNone(fold.pool_mean)

    def test_action_sum_with_different_context_weights(self):
        s = ("River", "BB", "3-bet", "HU", "Bet ≤40% pot")
        r = scored(
            [
                (
                    s,
                    (
                        {"call": [4] * 100, "fold": [0] * 100},
                        {"raise": [8] * 5, "fold": [0] * 5},
                    ),
                ),
                (s, ({"call": [2] * 5}, {"call": [3] * 90})),
            ],
            150,
        )
        for e in (e for e in r if e.matched):
            self.assertAlmostEqual(sum(a.bb100 for a in e.actions), e.raw)
            self.assertAlmostEqual(
                sum(a.difference for a in e.actions), e.hero_mean - e.pool_mean
            )
            self.assertAlmostEqual(sum(a.pool_frequency for a in e.actions), 1)
            self.assertAlmostEqual(e.pool_mean, 2)

    def test_permuted_hero_labels_control_false_confirmations(self):
        # Hold the outcomes fixed; permute Hero within each exchangeable table.
        rng = random.Random(32671)
        cells = {}
        tables = {}
        for cid, key in enumerate(CONFIRMATION, 1):
            if key[0] == "Preflop":
                pot = {
                    "First in": "Unraised",
                    "Facing open": "Single-raised",
                    "Facing 3-bet": "3-bet",
                    "Facing 4-bet+": "4-bet+",
                }[key[1]]
                spot = (
                    "Preflop",
                    {"Early": "UTG", "Middle": "HJ", "Late": "BTN", "Blinds": "BB"}[
                        key[2]
                    ],
                    pot,
                    "Multiway",
                    "Blind price" if key[1] == "First in" else "Raise ≤40% pot",
                )
            else:
                spot = (key[0], "BTN", key[1], key[2], "No bet")
            self.assertEqual(family(spot), key)
            cells[cid] = spot, key
            tables[cid] = []
            for table in range(12):
                seats = []
                for seat in range(4):
                    v = [rng.gauss(0, 12) for _ in range(20)]
                    seats.append((sum(v), sum(x * x for x in v)))
                tables[cid].append(seats)
        errors = 0
        for _ in range(200):
            actions, patterns = [], []
            for cid, groups in tables.items():
                totals = [[0.0, 0.0], [0.0, 0.0]]
                for seats in groups:
                    hero = rng.randrange(4)
                    for seat, (s, ss) in enumerate(seats):
                        t = totals[int(seat == hero)]
                        t[0] += s
                        t[1] += ss
                for side, (s, ss) in enumerate(totals):
                    n = 240 if side else 720
                    actions.append((cid, side, "call", n, n, s))
                    patterns.append(([(cid if side else -cid, 1)], n, (s, ss)))
            result = ranking.estimate(cells, actions, patterns, 6720)
            errors += any(e.status == "Confirmed" for e in result)
        self.assertLessEqual(errors, 10)

    def test_clustered_interval_and_distinct_hand_counts(self):
        spot = ("River", "BTN", "Single-raised", "HU", "No bet")
        cells = {1: (spot, family(spot))}
        # Each hand contributes a hero and a pool result with a fixed gap of one.
        values = [(3, 2), (-1, -2), (5, 4)]
        actions = [(1, 1, "bet", 3, 3, 7), (1, 0, "bet", 3, 3, 4)]
        patterns = [
            ([(-1, 1), (1, 1)], 1, [p, h, p * p, p * h, h * h]) for h, p in values
        ]
        e = next(
            e for e in ranking.estimate(cells, actions, patterns, 3) if not e.broad
        )
        self.assertEqual((e.hero_hands, e.pool_hands), (3, 3))
        self.assertAlmostEqual(e.raw, 100)
        self.assertAlmostEqual(e.se, 0)

    def test_exclusions_show_reason_room_and_composition_direction(self):
        import sqlite3
        from contextlib import closing
        from leakfinder.line_index import SCHEMA
        from leakfinder.spot_exclusions import breakdown, bias_message

        with closing(sqlite3.connect(":memory:")) as db:
            for ddl in SCHEMA:
                db.execute(ddl)
            for i in range(200):
                excluded = i >= 100
                db.execute(
                    "INSERT INTO spot_hands VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        i,
                        "iPoker",
                        1,
                        "Missing rake" if excluded else "",
                        "EUR",
                        200000,
                        "BB",
                        "River" if excluded else "Preflop",
                        120 if excluded else 2,
                        excluded,
                        "2025-01-13",
                        0,
                        0,
                        0,
                        b"",
                    ),
                )
            data = breakdown(db)
            self.assertEqual(data["rooms"], [("CoinPoker", 0, 0), ("iPoker", 100, 100)])
            self.assertEqual(data["reasons"], [("iPoker", "Missing rake", 100)])
            self.assertIn(("Last street", "River", 100.0), data["differences"])
            self.assertTrue(bias_message(data).startswith("Selection may bias"))
            self.assertEqual(breakdown(db, "CoinPoker")["totals"], [0, 0])

    def test_only_money_after_each_decision(self):
        h = coin(original("coin", 30))
        _, events = replay(h, metrics=False)
        net = settled_chips(h)
        self.assertTrue(net)
        lookup = {(e.player, e.ref): e for seq in events.values() for e in seq}
        later = []
        for actor, ref, line, ctx, v in decision_rows(h):
            e = lookup[actor, ref]
            before = h.stacks[actor] - e.remaining[actor]
            self.assertAlmostEqual(v, (net[actor] + before) / h.bb)
            if line[0] != "Preflop":
                later.append(before)
        self.assertGreater(max(later), 0)

    def test_population_only_hands_contribute_without_becoming_hero(self):
        with tempfile.TemporaryDirectory() as folder:
            db = connect(Path(folder) / "library.sqlite3")
            try:
                initialize(db)
                set_profile(db, {"iPoker": ["HeroDemo"]})
                import_file(db, SAMPLES / "CoinPoker-HeroDemo.txt")
                ranks, counts = ranking.report(db)
                self.assertEqual(counts, (0, 0))
                self.assertFalse(any(e.matched or not e.broad for e in ranks))
                self.assertGreater(
                    db.execute(
                        "SELECT sum(n) FROM spot_actions WHERE hero=0"
                    ).fetchone()[0],
                    0,
                )
                self.assertEqual(
                    db.execute("SELECT count(*) FROM spot_refs").fetchone()[0], 0
                )
            finally:
                db.close()

    def test_turn_equity_and_separate_side_pot(self):
        h = SimpleNamespace(
            stacks={"A": 100, "B": 200, "C": 400},
            survivors={"A", "B", "C"},
            awards={"A": 300, "B": 200},
            cards={
                "A": ("As", "Ac", "5h", "6h"),
                "B": ("Kh", "Kd", "4d", "5d"),
                "C": ("Js", "Jh", "9h", "8h"),
            },
            boards={
                "Turn": ("Ad", "Ks", "Jc", "2c"),
                "River": ("Ad", "Ks", "Jc", "2c", "7s"),
            },
            fees=0,
            room="Test",
            number="1",
        )
        equity_turn = equity(h, tuple(h.stacks), "Turn")
        wins = 0
        available = (
            set(DECK) - set(h.boards["Turn"]) - {c for p in h.cards.values() for c in p}
        )
        for r in available:
            scores = {
                n: best_plo_hand(p, [*h.boards["Turn"], r])[:2]
                for n, p in h.cards.items()
            }
            winners = [n for n, s in scores.items() if s == max(scores.values())]
            wins += int("A" in winners) / len(winners)
        self.assertAlmostEqual(equity_turn["A"], wins / len(available))
        ev = []
        remaining = h.stacks.copy()
        for n, amount in (("A", 100), ("B", 200), ("C", 200)):
            ev.append(
                SimpleNamespace(
                    player=n,
                    street="Turn",
                    live=tuple(h.stacks),
                    remaining=remaining.copy(),
                    action="call",
                    amount=amount,
                    allin=amount == remaining[n],
                )
            )
            remaining[n] -= amount
        events = {"Preflop": [], "Flop": [], "Turn": ev, "River": []}
        adjustments = payouts(h, events, {"A": 200, "B": 0, "C": -200})
        side = equity(h, ("B", "C"), "Turn")
        self.assertAlmostEqual(adjustments["Turn", "A"] + 300, 300 * equity_turn["A"])
        self.assertAlmostEqual(
            adjustments["Turn", "B"] + 200, 300 * equity_turn["B"] + 200 * side["B"]
        )
        self.assertAlmostEqual(sum(adjustments.values()), 0)

    def test_incremental_matches_full_and_repeat_import_is_idle(self):
        with tempfile.TemporaryDirectory() as d:
            db = connect(Path(d) / "test.sqlite3")
            self.addCleanup(db.close)
            try:
                initialize(db)
                set_profile(db, {"CoinPoker": ["HeroDemo"], "iPoker": ["HeroDemo"]})
                import_file(db, SAMPLES / "iPoker-HeroDemo-Review.xml")
                self.assertEqual(refresh(db), 4)
                import_file(db, SAMPLES / "CoinPoker-HeroDemo.txt")
                self.assertEqual(refresh(db), 320)
                import_file(db, SAMPLES / "CoinPoker-HeroDemo.txt")
                self.assertEqual(refresh(db), 0)
                # A new revision may make an existing origin unusable.
                with db:
                    hid = db.execute("SELECT min(id) FROM hands").fetchone()[0]
                    db.execute("UPDATE hands SET conflict=1 WHERE id=?", (hid,))
                    db.execute(
                        "UPDATE hand_changes SET revision=(SELECT max(revision)+1 FROM hand_changes) WHERE hand=?",
                        (hid,),
                    )
                self.assertEqual(refresh(db), 1)
                warm, counts = ranking.report(db)
                self.assertEqual(refresh(db), 0)
                with db:
                    db.execute("DELETE FROM spot_cursor")
                cold, other = ranking.report(db)
                self.assertEqual(counts, other)
                self.assertEqual([asdict(e) for e in warm], [asdict(e) for e in cold])
            finally:
                db.close()

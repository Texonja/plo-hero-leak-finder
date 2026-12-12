"""Deduplicated mistakes and the hand counts used by the review screens."""

import json
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property

from .distill_explanation import judge_rows, judge_spans, played
from .distill_facts import project
from .distill_features import features
from .distill_runtime import hide_cheap_entry, load as load_model
from .explorer import session_keys
from .replay_view import hero_decisions
from .review_queue import ReviewItem, _guide_key, cached_guides, restore_items, save_guides, update_guides
from .storage import cohort
from .vendor.primitives import best_plo_hand

JUDGE = "distilled-sol-a2"
CHEAP_ENTRIES = ("first in", "over a limp", "vs an open")
CHEAP_CALL_GROUPS = tuple(f"Preflop call {entry} " for entry in CHEAP_ENTRIES)
CARD_FORMAT = 1
SCOPES = ("Last session", "Previous session", "Last 5 sessions", "All hands")
HAND_TYPES = (
    "high card", "one pair", "two pair", "trips", "a straight", "a flush",
    "a full house", "quads", "a straight flush",
)


def month_label(month):
    return date.fromisoformat(month + "-01").strftime("%B %Y")


def decision_group(snapshot, action):
    raises = sum(a.street == "Preflop" and a.action == "raise" for a in snapshot.history)
    if snapshot.street == "Preflop":
        price = (
            {1: CHEAP_ENTRIES[2], 2: "vs a 3-bet"}.get(raises, "vs a 4-bet or more")
            if raises else
            CHEAP_ENTRIES[1] if any(a.action == "call" for a in snapshot.history)
            else CHEAP_ENTRIES[0]
        )
        holding = ("without an ace", "with one ace", "with aces")[
            min(2, sum(c[0] == "A" for c in snapshot.hero_cards))
        ]
    else:
        price = {
            0: "in a limped pot", 1: "in a single-raised pot", 2: "in a 3-bet pot",
        }.get(raises, "in a 4-bet pot or bigger")
        holding = "with " + HAND_TYPES[best_plo_hand(snapshot.hero_cards, snapshot.board)[0]]
    return f"{snapshot.street} {action} {price} {holding}"


@dataclass(frozen=True)
class Flag:
    item: ReviewItem
    group: str
    bb: float
    month: str
    session: str

    @property
    def action_number(self):
        # CoinPoker line numbers and iPoker action numbers increase throughout a hand.
        return int(self.item.ref.rsplit(" ", 1)[-1])

    @property
    def visible(self):
        if self.item.node == "sb_fold_reference":
            return False
        # These group keys are persisted with every flag, including in existing libraries.
        cheap_call = self.group.startswith(CHEAP_CALL_GROUPS)
        return self.item.node != JUDGE or not cheap_call or not hide_cheap_entry(self.item.position, self.item.cards)


@dataclass(frozen=True)
class Recurring:
    name: str
    flags: tuple


def deduplicate(items):
    chosen = {}
    for item in items:
        key = item.hand, item.ref
        rank = (bool(item.suggested), item.node != JUDGE, item.priority)
        if key not in chosen or rank > chosen[key][0]:
            chosen[key] = rank, item
    return tuple(item for _, item in chosen.values())


def recurring(flags):
    groups = defaultdict(list)
    for flag in flags:
        groups[flag.group].append(flag)
    return tuple(sorted(
        (Recurring(name, tuple(sorted(examples, key=lambda f: -f.bb))) for name, examples in groups.items()
         if len(examples) >= 10 and len({f.session for f in examples if f.session}) >= 3),
        key=lambda g: (-len(g.flags), -g.flags[0].bb, g.name),
    ))


@dataclass
class MistakeIndex:
    flags: tuple
    sessions: dict
    months: dict
    played: dict
    imported: dict
    card_format: int = CARD_FORMAT

    @cached_property
    def first_flags(self):
        first = {}
        for flag in self.flags:
            if not flag.visible:
                continue
            previous = first.get(flag.item.hand)
            if previous is None or flag.action_number < previous.action_number:
                first[flag.item.hand] = flag
        return tuple(flag for flag in self.flags if first.get(flag.item.hand) is flag)

    def room_months(self, room):
        counts = Counter()
        for key, values in self.months.items():
            if room in ("Both", key):
                counts.update(values)
        return counts

    def monthly(self, room):
        counts = self.room_months(room)
        flags = Counter(f.month for f in self.first_flags if room in ("Both", f.item.room))
        return [(month, counts[month], 100 * flags[month] / counts[month])
                for month in sorted(counts, reverse=True)]

    def select(self, room, scope, street):
        flags = (f for f in self.first_flags if room in ("Both", f.item.room))
        if scope == "All hands":
            hands = sum(n for r, n in self.played.items() if room in ("Both", r))
        elif scope in SCOPES:
            sessions = {
                session: n for r, counts in self.sessions.items() if room in ("Both", r)
                for session, n in counts.items()
            }
            ordered = sorted(sessions, reverse=True)
            keep = set(ordered[1:2] if scope == "Previous session" else
                       ordered[:5] if scope == "Last 5 sessions" else ordered[:1])
            hands = sum(sessions[s] for s in keep)
            flags = (f for f in flags if f.session in keep)
        else:
            hands = self.room_months(room)[scope]
            flags = (f for f in flags if f.month == scope)
        return tuple(f for f in flags if street in ("All streets", f.item.street)), hands


def _restore(payload):
    rows, sessions, months, counts, imported, *version = (
        json.loads(zlib.decompress(payload))
    )
    items = restore_items(row[0] for row in rows)
    flags = tuple(Flag(item, *row[1:]) for item, row in zip(items, rows, strict=True))
    return MistakeIndex(flags, sessions, months, counts, imported, version[0] if version else 0)


def _save(db, revision, index):
    payload = zlib.compress(json.dumps((
        [(vars(f.item), f.group, f.bb, f.month, f.session) for f in index.flags],
        index.sessions, index.months, index.played, index.imported, index.card_format,
    ), separators=(",", ":")).encode("utf-8"), 1)
    with db:
        db.execute("INSERT OR REPLACE INTO mistake_view_v1 VALUES(1,?,?)", (revision, payload))


def _legacy_card(item):
    return any(not heading for heading, _ in item.judge_rows)


def _refresh_cards(db, flags, rule_cards, progress):
    """Update old display rows using the saved flags, without scoring again."""
    by_hand = defaultdict(dict)
    for i, flag in enumerate(flags):
        item = flag.item
        if _legacy_card(item) or (item.node != JUDGE and (item.hand, item.ref) in rule_cards):
            by_hand[item.hand, item.hero][item.ref] = i
    if not by_hand:
        return flags
    updated = list(flags)
    for n, ((hand, hero), refs) in enumerate(by_hand.items(), 1):
        for event, snap in hero_decisions(db, hand, hero, "All streets"):
            if event.ref not in refs:
                continue
            i = refs[event.ref]
            flag = flags[i]
            item = flag.item
            if item.node == JUDGE or event.allin:
                facts = project(event, snap)
                vector = features(facts)
                if item.node == JUDGE:
                    rows = judge_rows(facts, vector)
                    explanation = "".join(text for text, _ in judge_spans(rows))
                    item = replace(item, judge_rows=rows, explanation=explanation)
                else:
                    item = replace(item, played=played(facts, vector)[0])
            updated[i] = replace(flag, item=item)
        if progress and n % 500 == 0:
            progress(n)
    return tuple(updated)


def _roster(db, wanted):
    sessions, months = defaultdict(Counter), defaultdict(Counter)
    played, stamps = Counter(), {}
    # session_keys keeps the same 45-minute rule as the hand histories.
    def rows():
        for row in db.execute("""SELECT q.hand,h.room,h.day,f.stamp FROM cohort q
            JOIN hands h ON h.id=q.hand JOIN facts f ON f.hand=q.hand
            ORDER BY h.room,julianday(replace(f.stamp,'/','-')),q.hand"""):
            played[row["room"]] += 1
            month = (row["day"] or "")[:7]
            try:
                date.fromisoformat(month + "-01")
            except ValueError:
                month = ""
            if month:
                months[row["room"]][month] += 1
            if row["hand"] in wanted:
                stamps[row["hand"]] = month
            yield row

    flag_dates = {}
    for session, hand in session_keys(rows()):
        start, room = session.rsplit(" · ", 1)
        if not start.startswith("Unknown"):
            sessions[room][session] += 1
        else:
            session = ""
        if hand in stamps:
            flag_dates[hand] = stamps[hand], session
    return flag_dates, sessions, months, played


def load_index(db, revision, progress=None, workload=None):
    """Reuse the guide cache and compute extra facts only for flagged decisions."""
    load_model()  # Never read or write a rules-only index if the model is unavailable.
    db.execute("""CREATE TABLE IF NOT EXISTS mistake_view_v1(
        id INTEGER PRIMARY KEY,revision TEXT,payload BLOB)""")
    prior = db.execute("SELECT revision,payload FROM mistake_view_v1 WHERE id=1").fetchone()
    previous = None
    if prior:
        try:
            previous = _restore(prior[1])
        except (ValueError, TypeError, IndexError, KeyError, zlib.error):
            prior = None
    if prior and prior[0] == revision:
        rule_cards = {(f.item.hand, f.item.ref) for f in previous.flags if f.item.node != JUDGE} if (
            previous.card_format < CARD_FORMAT
        ) else set()
        flags = _refresh_cards(db, previous.flags, rule_cards, progress)
        if flags is not previous.flags or previous.card_format < CARD_FORMAT:
            previous.flags = flags
            previous.card_format = CARD_FORMAT
            _save(db, revision, previous)
        return previous

    db.execute("BEGIN")
    try:
        items = cached_guides(db, "Both", revision, critiques_only=True)
        cohort(db, "Both")
        guide = None
        if items is None:
            guide = update_guides(db, "Both", revision, progress, workload=workload)
            items = guide.critiques
        by_hand = defaultdict(list)
        for item in deduplicate(items):
            by_hand[item.hand].append(item)
        flag_dates, sessions, months, played = _roster(db, by_hand)
        imported = dict(db.execute("SELECT room,count(*) FROM hands GROUP BY room"))
        old = {}
        prior_key = _guide_key(prior[0]) if prior else None
        if prior_key:
            watermark, _ = prior_key
            changed = {r[0] for r in db.execute(
                "SELECT DISTINCT hand FROM hand_changes WHERE revision>?", (watermark,)
            )}
            old = {(f.item.hand, f.item.hero, f.item.ref): f
                   for f in previous.flags if f.item.hand not in changed}
        flags = []
        rule_cards = set()
        for hid, cards in by_hand.items():
            replay = None
            for item in cards:
                previous_flag = old.get((hid, item.hero, item.ref))
                if previous_flag is None:
                    if replay is None:
                        replay = {event.ref: (event, snap) for event, snap in
                                  hero_decisions(db, hid, item.hero, "All streets")}
                    event, snap = replay[item.ref]
                    facts = decision_group(snap, item.action), (snap.pot + event.amount) / snap.bb
                else:
                    facts = previous_flag.group, previous_flag.bb
                    older = previous_flag.item
                    if _legacy_card(item) and older.judge_rows and not _legacy_card(older):
                        item = replace(item, judge_rows=older.judge_rows, explanation=older.explanation)
                if item.node != JUDGE:
                    if (previous_flag is not None and previous.card_format == CARD_FORMAT
                            and previous_flag.item.node == item.node):
                        item = replace(item, played=previous_flag.item.played)
                    else:
                        rule_cards.add((hid, item.ref))
                flags.append(Flag(item, *facts, *flag_dates[hid]))
        flags.sort(key=lambda f: (-f.bb, -f.item.hand, f.item.ref))
        flags = _refresh_cards(db, tuple(flags), rule_cards, progress)
    except BaseException:
        db.rollback()
        raise
    db.commit()
    if guide is not None:
        save_guides(db, "Both", revision, guide)
    result = MistakeIndex(flags, sessions, months, played, imported)
    _save(db, revision, result)
    return result

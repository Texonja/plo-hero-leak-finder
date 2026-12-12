"""Incremental matched-spot totals, hand clusters and settlement diagnostics."""

import json
import zlib
from array import array
from collections import defaultdict

from .engine import replay
from .importers import Record, STREETS, decode
from .line_outcomes import decision_rows
from .spot_family import family
from .statistics import chip_check, settled_chips
from .storage import profile

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS spot_cursor(id INTEGER PRIMARY KEY,aliases TEXT,last_id INTEGER,revision INTEGER,tie INTEGER)",
    "CREATE TABLE IF NOT EXISTS spot_cells(id INTEGER PRIMARY KEY,spot TEXT,context TEXT,family TEXT, UNIQUE(spot,context))",
    "CREATE TABLE IF NOT EXISTS spot_hands(hand INTEGER PRIMARY KEY,room TEXT,selected INTEGER,reason TEXT,currency TEXT,bb INTEGER,pos TEXT,street TEXT,pot REAL,showdown INTEGER,day TEXT,rake_field INTEGER,fees INTEGER,gross INTEGER,payload BLOB)",
    "CREATE INDEX IF NOT EXISTS spot_roster ON spot_hands(selected,room,reason)",
    "CREATE TABLE IF NOT EXISTS spot_refs(hand INTEGER,ref TEXT,cell INTEGER, PRIMARY KEY(hand,ref)) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS spot_ref_cell ON spot_refs(cell,hand)",
    "CREATE TABLE IF NOT EXISTS spot_actions(cell INTEGER,hero INTEGER,action TEXT,tries INTEGER,n INTEGER,y REAL,PRIMARY KEY(cell,hero,action)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS spot_patterns(shape TEXT PRIMARY KEY,k INTEGER,moments BLOB) WITHOUT ROWID",
)


def pack(obj):
    return json.dumps(obj, separators=(",", ":"))


def combine(left, right):
    return array(
        "d", (a + b for a, b in zip(array("d", left), array("d", right), strict=True))
    ).tobytes()


def hand_from_origins(db, hid, row):
    # Keep replay references anchored to the first history. A later copy can
    # supply additional showdown cards or the first verified chip ledger.
    room, _, cards, first, loc, raw = row
    hand = decode(Record(room, zlib.decompress(raw).decode(), loc))
    hand.cards = json.loads(cards)
    copies = db.execute(
        "SELECT locator,raw FROM origins WHERE hand=? AND rowid>? ORDER BY rowid",
        (hid, first),
    )
    for loc, raw in copies:
        replay(hand, metrics=False)
        if settled_chips(hand):
            break
        other = decode(Record(room, zlib.decompress(raw).decode(), loc))
        replay(other, metrics=False)
        if settled_chips(other):
            hand.awards = other.awards
            hand.fees = other.fees
            hand.rake_recorded = other.rake_recorded
            hand.reported_bets = other.reported_bets
            hand.reported_pot = other.reported_pot
            break
    return hand


def accumulate(data, actions, patterns, sign):
    rows, blocks = data
    for cell, side, action, attempts, n, y in rows:
        totals = actions[cell, side, action]
        totals[0] += sign * attempts
        totals[1] += sign * n
        totals[2] += sign * y
    for block in blocks:
        shape = pack([(atom, n) for atom, n, _ in block])
        values = [y for _, _, y in block]
        moments = [*values, *(a * b for i, a in enumerate(values) for b in values[i:])]
        if shape not in patterns:
            patterns[shape] = [0, [0.0] * len(moments)]
        count, sums = patterns[shape]
        patterns[shape][0] = count + sign
        for i, v in enumerate(moments):
            sums[i] += sign * v


def refresh(db, progress=None):
    """A first scan also supports libraries predating hand_changes."""
    with db:
        for ddl in SCHEMA:
            db.execute(ddl)
    db.create_function("spot_add", 2, combine)
    lookup = {}
    changed = 0
    while True:
        with db:
            db.execute("BEGIN IMMEDIATE")
            aliases = profile(db)
            key = pack(aliases)
            state = db.execute(
                "SELECT aliases,last_id,revision,tie FROM spot_cursor"
            ).fetchone()
            if not state or state[0] != key:
                for table in (
                    "spot_refs",
                    "spot_actions",
                    "spot_patterns",
                    "spot_hands",
                ):
                    db.execute("DELETE FROM " + table)
                lookup.clear()
                revision = db.execute(
                    "SELECT coalesce(max(revision),0) FROM hand_changes"
                ).fetchone()[0]
                db.execute(
                    "INSERT OR REPLACE INTO spot_cursor VALUES(1,?,0,?,9223372036854775807)",
                    (key, revision),
                )
                last_id = 0
            else:
                _, last_id, revision, tie = state
            if last_id >= 0:
                ids = [
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM hands WHERE id>? ORDER BY id LIMIT 500",
                        (last_id,),
                    )
                ]
                db.execute(
                    "UPDATE spot_cursor SET last_id=?", (ids[-1] if ids else -1,)
                )
                if not ids:
                    continue
            else:
                changes = db.execute(
                    """SELECT revision,hand FROM hand_changes
                    WHERE (revision,hand)>(?,?) ORDER BY revision,hand LIMIT 500""",
                    (revision, tie),
                ).fetchall()
                if not changes:
                    return changed
                ids = [r[1] for r in changes]
                db.execute(
                    "UPDATE spot_cursor SET revision=?,tie=?", tuple(changes[-1])
                )
            actions = defaultdict(lambda: [0, 0, 0.0])
            patterns = {}
            for hid in ids:
                old = db.execute(
                    "SELECT payload FROM spot_hands WHERE hand=?", (hid,)
                ).fetchone()
                if old:
                    accumulate(
                        json.loads(zlib.decompress(old[0])), actions, patterns, -1
                    )
                    db.execute("DELETE FROM spot_refs WHERE hand=?", (hid,))
                    db.execute("DELETE FROM spot_hands WHERE hand=?", (hid,))
                row = db.execute(
                    """SELECT h.room,h.hint,h.cards,o.rowid,o.locator,o.raw FROM hands h
                    JOIN origins o ON o.rowid=(SELECT min(rowid) FROM origins WHERE hand=h.id)
                    WHERE h.id=? AND h.conflict=0 AND h.id NOT IN (SELECT hand FROM splash_hands)""",
                    (hid,),
                ).fetchone()
                if not row:
                    continue
                room, hint = row[:2]
                hand = hand_from_origins(db, hid, row)
                seated = set(hand.seats.values()).intersection(aliases.get(room, ()))
                hero = next(iter(seated)) if len(seated) == 1 else None
                if hint and hint != hero:
                    hero = None
                counts = defaultdict(lambda: [0, 0, 0.0])
                clusters = defaultdict(dict)
                refs = []
                for actor, ref, line, ctx, result in decision_rows(hand):
                    if actor != hero and actor in seated:
                        continue
                    spot, action = line[:-1], line[-1]
                    key = spot, ctx
                    if key not in lookup:
                        group = family(spot)
                        args = pack(spot), pack(ctx)
                        db.execute(
                            "INSERT OR IGNORE INTO spot_cells(spot,context,family) VALUES(?,?,?)",
                            (*args, pack(group)),
                        )
                        cid = db.execute(
                            "SELECT id FROM spot_cells WHERE spot=? AND context=?", args
                        ).fetchone()[0]
                        lookup[key] = cid, group or spot
                    cid, group = lookup[key]
                    side = int(actor == hero)
                    c = counts[cid, side, action]
                    c[0] += 1
                    if result is not None:
                        c[1] += 1
                        c[2] += result
                        atom = cid if side else -cid
                        n, y = clusters[group].get(atom, (0, 0))
                        clusters[group][atom] = n + 1, y + result
                    if side:
                        refs.append((hid, ref, cid))
                net, reason, gross = chip_check(hand)
                day = hand.date[:10].replace("/", "-")
                street = next(
                    (st for st in reversed(STREETS) if hand.boards.get(st)), "Preflop"
                )
                # Use a common observable pot in both groups; remove unmatched
                # final wagers even if the recorded payout cannot be verified.
                paid = sum(hand.spent.values())
                if hand.room == "iPoker":
                    commits = sorted(hand.final_commits.values(), reverse=True)
                    if len(commits) > 1:
                        paid -= max(0, commits[0] - commits[1])
                data = (
                    [[*key, *v] for key, v in counts.items()],
                    [
                        [(atom, *v) for atom, v in sorted(block.items())]
                        for block in clusters.values()
                    ],
                )
                accumulate(data, actions, patterns, 1)
                db.executemany("INSERT INTO spot_refs VALUES(?,?,?)", refs)
                db.execute(
                    "INSERT INTO spot_hands VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        hid,
                        room,
                        int(hero is not None),
                        reason,
                        hand.currency,
                        hand.bb,
                        hand.pos.get(hero, ""),
                        street,
                        paid / hand.bb,
                        int(len(hand.survivors) > 1 and street == "River"),
                        day,
                        int(hand.rake_recorded),
                        hand.fees,
                        gross,
                        zlib.compress(pack(data).encode(), 1),
                    ),
                )
            db.executemany(
                """INSERT INTO spot_actions VALUES(?,?,?,?,?,?) ON CONFLICT(cell,hero,action)
                DO UPDATE SET tries=tries+excluded.tries,n=n+excluded.n,y=y+excluded.y""",
                ((*key, *values) for key, values in actions.items()),
            )
            db.executemany(
                """INSERT INTO spot_patterns VALUES(?,?,?) ON CONFLICT(shape)
                DO UPDATE SET k=k+excluded.k,moments=spot_add(moments,excluded.moments)""",
                (
                    (shape, n, array("d", values).tobytes())
                    for shape, (n, values) in patterns.items()
                ),
            )
        changed += len(ids)
        if progress:
            progress(changed)

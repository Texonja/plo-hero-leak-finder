"""State-before-action returns standardized to Hero's matched opportunities."""

import json
from array import array
from collections import defaultdict
from dataclasses import dataclass, field
from math import erfc, inf, sqrt, fsum
from statistics import NormalDist

from .line_index import refresh
from .spot_family import CONFIRMATION

NORMAL = NormalDist()
Z95 = NORMAL.inv_cdf(0.975)


@dataclass
class Action:
    name: str
    hero_frequency: float
    pool_frequency: float
    hero_mean: float | None
    pool_mean: float | None
    difference: float
    bb100: float


@dataclass
class Estimate:
    line: tuple
    broad: bool = False
    matched: int = 0
    pool: int = 0
    hero_hands: int = 0
    pool_hands: int = 0
    hero_mean: float | None = None
    pool_mean: float | None = None
    raw: float | None = None
    se: float = inf
    interval: tuple | None = None
    adjusted: tuple | None = None
    minimum: float | None = None
    width: float | None = None
    status: str = "Exploratory"
    actions: list = field(default_factory=list)
    cells: list = field(default_factory=list, repr=False)


def correct_family(estimates):
    family = [e for e in estimates if e.broad]

    def pvalue(e):
        if e.raw is None or e.matched < 200 or e.se == inf:
            return 1.0
        if e.se == 0:
            return 1.0 if e.raw == 0 else 0.0
        return erfc(abs(e.raw / e.se) / sqrt(2))

    ordered = sorted(family, key=pvalue)
    for current in ordered:
        remaining = len(CONFIRMATION)
        for other in ordered:
            if other is current:
                continue
            if pvalue(other) >= 0.05 / remaining:
                break
            remaining -= 1
        critical = NORMAL.inv_cdf(1 - 0.025 / remaining)
        if current.raw is None or current.se == inf:
            continue
        margin = critical * current.se
        current.adjusted = (current.raw - margin, current.raw + margin)
        if current.matched >= 200:
            current.minimum = margin
            if current.adjusted[1] < 0:
                current.status = "Confirmed"


def estimate(cells, actions, patterns, hands):
    """The pool uses the same context weights for every action in a spot."""
    estimates = {key: Estimate(key, broad=True) for key in CONFIRMATION}
    bycell = defaultdict(lambda: [{}, {}])
    for cid, side, action, tries, n, y in actions:
        if tries and side and cells[cid][0]:
            key = cells[cid][0]
            estimates.setdefault(key, Estimate(key))
        if n:
            bycell[cid][side][action] = (n, y)
    parts = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0, 0.0, 0.0]))
    weights = {}
    for cid, (p, h) in bycell.items():
        if not (p and h):
            continue
        nh = sum(n for n, _ in h.values())
        np = sum(n for n, _ in p.values())
        w = nh / np
        mu = sum(y for _, y in p.values()) / np
        weights[cid] = (w, mu)
        for key in filter(None, cells[cid]):
            e = estimates[key]
            e.cells.append(cid)
            e.matched += nh
            e.pool += np
            for i, side, weight in ((0, h, 1), (2, p, w)):
                for action, (n, y) in side.items():
                    v = parts[key][action]
                    v[i] += weight * n
                    v[i + 1] += weight * y
    for key, actions_by_name in parts.items():
        e = estimates[key]
        h = e.matched
        e.hero_mean = fsum(v[1] for v in actions_by_name.values()) / h
        e.pool_mean = fsum(v[3] for v in actions_by_name.values()) / h
        e.raw = (e.hero_mean - e.pool_mean) * h * 100 / hands
        for name in ("fold", "check", "call", "bet", "raise"):
            if name in actions_by_name:
                nh, yh, np, yp = actions_by_name[name]
                diff = (yh - yp) / h
                e.actions.append(
                    Action(
                        name,
                        nh / h,
                        np / h,
                        yh / nh if nh else None,
                        yp / np if np else None,
                        diff,
                        diff * h * 100 / hands,
                    )
                )
    # Each pattern is a group of independent hands with the same matched-cell
    # membership and decision counts. The cross-products retain covariance for
    # repeated decisions and for Hero and opponents appearing in the same deal.
    squares = defaultdict(float)
    for shape, k, moments in patterns:
        groups = defaultdict(list)
        for i, (atom, n) in enumerate(shape):
            cid = abs(atom)
            if cid in weights:
                for key in filter(None, cells[cid]):
                    groups[key].append((i, atom, n))
        length = len(shape)
        for key, entries in groups.items():
            e = estimates[key]
            e.hero_hands += k * any(a > 0 for _, a, _ in entries)
            e.pool_hands += k * any(a < 0 for _, a, _ in entries)
            shift = 0.0
            coefficients = []
            for i, atom, n in entries:
                w, mu = weights[abs(atom)]
                coef = 1 if atom > 0 else -w
                center = mu + (e.hero_mean - e.pool_mean if atom > 0 else 0.0)
                shift -= coef * n * center
                coefficients.append((i, coef))
            ss = k * shift**2 + 2 * shift * sum(c * moments[i] for i, c in coefficients)
            for idx, (i, ci) in enumerate(coefficients):
                first = length + i * length - i * (i - 1) // 2
                for j, cj in coefficients[idx:]:
                    ss += ci * cj * (1 if i == j else 2) * moments[first + j - i]
            squares[key] += max(0.0, ss)
    for key, e in estimates.items():
        if e.raw is None:
            continue
        smallest = min(e.hero_hands, e.pool_hands)
        if smallest >= 2:
            e.se = sqrt(squares[key] * smallest / (smallest - 1)) * 100 / hands
        e.interval = (e.raw - Z95 * e.se, e.raw + Z95 * e.se)
        e.width = 2 * Z95 * e.se
    correct_family(estimates.values())
    return sorted(estimates.values(), key=lambda e: (e.raw is None, e.raw or 0, e.line))


def report(db, room="Both", progress=None, *, confirmation_only=False):
    refresh(db, progress)
    with db:
        db.execute("BEGIN")
        counts = tuple(
            db.execute(
                """SELECT count(*),coalesce(sum(reason<>''),0) FROM spot_hands
            WHERE selected=1 AND (?='Both' OR room=?)""",
                (room, room),
            ).fetchone()
        )
        cells = {
            cid: (() if confirmation_only else tuple(json.loads(spot)), tuple(json.loads(group)))
            for cid, spot, group in db.execute(
                """SELECT id,spot,family FROM spot_cells
                WHERE (?='Both' OR json_extract(context,'$[0]')=?)
                AND (NOT ? OR family<>'[]')""",
                (room, room, confirmation_only),
            )
        }
        actions = (
            r
            for r in db.execute(
                "SELECT cell,hero,action,tries,n,y FROM spot_actions WHERE tries>0 ORDER BY cell,hero,action"
            )
            if r[0] in cells
        )
        patterns = (
            (json.loads(shape), k, array("d", mom))
            for shape, k, mom in db.execute(
                "SELECT shape,k,moments FROM spot_patterns WHERE k>0"
            )
        )
        return estimate(cells, actions, patterns, counts[0]), counts

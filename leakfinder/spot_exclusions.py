"""Which selected hands can supply a return, and how exclusions change the sample."""

from collections import Counter, defaultdict
from math import erfc, sqrt

from .importers import SCALE


def breakdown(db, room="Both"):
    counts = defaultdict(lambda: [0, 0])
    reasons = Counter()
    totals = [0, 0]
    rooms = defaultdict(lambda: [0, 0])
    for site in ("CoinPoker", "iPoker") if room == "Both" else (room,):
        rooms[site] = [0, 0]
    rows = db.execute(
        """SELECT room, reason, currency, bb, pos, street,
        CASE WHEN pot<10 THEN '<10' WHEN pot<40 THEN '10–<40' WHEN pot<100 THEN '40–<100' ELSE '100+' END,
        showdown, substr(day,1,7), count(*) FROM spot_hands
        WHERE selected AND (?='Both' OR room=?) GROUP BY 1,2,3,4,5,6,7,8,9""",
        (room, room),
    )
    for site, reason, currency, bb, pos, street, pot, sd, month, n in rows:
        side = int(bool(reason))
        rooms[site][side] += n
        totals[side] += n
        if reason:
            reasons[site, reason] += n
        for dim, key in (
            ("Big blind", f"{currency} {bb / SCALE:g}"),
            ("Position", pos),
            ("Last street", street),
            ("Pot (BB)", pot),
            ("Showdown", "Yes" if sd else "No"),
            ("Month", month),
        ):
            counts[dim, key or "Unknown"][side] += n
    differences = []
    a, b = totals
    for (dim, key), (inc, exc) in counts.items():
        if not a or not b:
            continue
        pi, pe = inc / a, exc / b
        avg = (inc + exc) / (a + b)
        se = sqrt(avg * (1 - avg) * (1 / a + 1 / b))
        if se and erfc(abs(pe - pi) / se / sqrt(2)) * len(counts) < 0.05:
            differences.append((dim, key, 100 * (pe - pi)))
    differences.sort(key=lambda d: -abs(d[2]))
    return dict(
        totals=totals,
        rooms=sorted((k, *v) for k, v in rooms.items()),
        reasons=sorted((site, reason, n) for (site, reason), n in reasons.items()),
        composition=sorted(
            (dim, key, inc, exc) for (dim, key), (inc, exc) in counts.items()
        ),
        differences=differences,
    )


def bias_message(data):
    terms = []
    seen = set()
    for dim, key, diff in data["differences"]:
        if dim not in seen:
            terms.append(
                f"{dim} {key} is {'under' if diff > 0 else 'over'}represented by {abs(diff):.1f} pp"
            )
            seen.add(dim)
        if len(terms) == 2:
            break
    if terms:
        return (
            "Selection may bias the ranking. Among verified hands, compared with excluded hands, "
            + " and ".join(terms)
            + "."
        )
    if not all(data["totals"]):
        return "A comparison of verified and excluded hands requires both groups."
    return "No composition difference reached the adjusted 5% threshold."

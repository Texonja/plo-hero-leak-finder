"""Source audit for the archived PokerData PLO4 reference."""

from collections import defaultdict
from functools import cache
from pathlib import Path


def hand_key(cards):
    suits = defaultdict(list)
    for rank, suit in cards:
        suits[suit].append(rank)
    return "/".join(sorted("".join(sorted(ranks)) for ranks in suits.values()))


@cache
def fold_weights():
    rows = Path(__file__).with_name("sb_fold_100bb.tsv").read_text(encoding="utf-8")
    return {
        key: float(value) for key, value in (line.split() for line in rows.splitlines())
    }

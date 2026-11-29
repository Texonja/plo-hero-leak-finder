"""Predeclared confirmation family. The members depend only on the state before acting."""

from itertools import product

POSITIONS = ("Early", "Middle", "Late", "Blinds")
PREFLOP = ("First in", "Facing open", "Facing 3-bet", "Facing 4-bet+")
# Fixed Cartesian products: 16 preflop and 12 postflop hypotheses.
CONFIRMATION = (
    *(("Preflop", situation, pos) for situation, pos in product(PREFLOP, POSITIONS)),
    *product(("Flop", "Turn", "River"), ("Single-raised", "3-bet"), ("HU", "Multiway")),
)


def family(spot):
    street, pos, pot, players, faced = spot
    if street != "Preflop":
        return (street, pot, players) if pot in ("Single-raised", "3-bet") else ()
    if pot == "Unraised" and faced == "Blind price":
        situation = "First in"
    elif faced.startswith("Raise "):
        situation = {
            "Single-raised": "Facing open",
            "3-bet": "Facing 3-bet",
            "4-bet+": "Facing 4-bet+",
        }.get(pot)
    else:
        return ()
    group = (
        "Blinds"
        if pos in ("SB", "BB", "BTN/SB")
        else "Late"
        if pos in ("BTN", "CO")
        else "Middle"
        if pos in ("HJ", "MP", "LJ")
        else "Early"
    )
    return (street, situation, group) if situation else ()

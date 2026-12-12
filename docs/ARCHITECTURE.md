# How Leak Finder reviews a hand

Leak Finder reads completed PLO4 hand histories. All processing, including model scoring, runs on the player's computer.

```mermaid
flowchart TD
    A[CoinPoker text or iPoker XML] --> B[Local SQLite library]
    B --> C[Replay up to the decision]
    C --> D[PLO4 evaluator and betting history]
    D --> E[Built-in rules]
    D --> F[84 inputs for Decision Judge]
    F --> G[210 decision trees]
    E --> H[Merge flags and apply display filters]
    G --> H
    H --> I[First visible mistake in each hand]
    I --> J[Review cards, recurring leaks and monthly counts]
```

## From hand history to decision

The [importer](../leakfinder/importers.py) reads the original records. The
[betting ledger](../leakfinder/engine.py) tracks the pot, stacks, players still
in the hand and the price of each action. The library keeps each source record
so a review card can open the [replay](../leakfinder/replay_view.py) at the exact decision.

CoinPoker hands marked `SPLASH dropped` carry extra money that changes the
price of a call. Only Luck and variance uses these hands. An ordinary
`Splash Fee` in the summary does not trigger the filter.

## Two ways to flag a play

**Rules** check specific betting situations. For example, after an open and
four calls, flat-calling aces from the big blind closes the action. A rule
can suggest a squeeze and show the legal raise size.

**Decision Judge** scores the recorded check, call, bet or raise. Its
[inputs](../leakfinder/distill_features.py) describe the player's four cards,
the board, the betting history, the action and the stacks. The evaluator uses
exactly two hole cards and three board cards. The [decision snapshot](../leakfinder/distill_facts.py)
excludes names, opponents' cards, future cards and the result.

### Training and local scoring

The large language model Sol 6.2 graded 100,000 opponent decisions from hands
with recorded showdown cards. A smaller model learned to reproduce its grades.
This is called **knowledge distillation**. The development set contained 90,000
decisions. Only decisive grades trained the trees. A separate 10,000 decisions
were reserved for testing.

At startup the app checks the bundled model against its expected SHA-256
digest. The [scorer](../leakfinder/distill_inference.py) follows one path in
each of 210 gradient-boosted trees, adds the leaf values to a starting score
and applies the logistic function. A score above 0.9852130489 triggers a flag.
The app needs no network connection or language model at runtime.

The score measures agreement with the teacher. It does not estimate the BB
lost on a play. The test sample cannot establish how reliably the judge
handles hands that end before showdown, including successful bluffs.
See [Methodology](METHODOLOGY.md) for the measurements and limitations.

## What appears in review

When both sources flag the same decision, the [review list](../leakfinder/mistakes.py)
prefers a card with a specific alternative. It hides model flags for selected
cheap preflop calls, then keeps the first visible flag in each hand. The
cards are sorted by the pot plus the chips put in on that decision.

The library records changed hands so later imports can update the review
index. Its cache key includes the model fingerprint. Top leaks and Your style
vs the pool compare play with the local pool independently of the model.

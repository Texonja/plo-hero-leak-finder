# Decision judge methodology

The judge follows one rule: a false alarm is worse than a missed mistake.

Decision judge is an offline gradient-boosted model distilled from the large language model Sol 6.2. The corpus contains 100,000 labeled PLO4 decisions by opponents whose cards were recorded at showdown. The model scores checks, calls, bets and raises. Its coverage figures apply to the corresponding samples.

## Validation

The development set has 90,000 decisions in five folds. The independent test set has 10,000 decisions. Hands and players are disjoint across all partitions. The score threshold of **0.9852130489** was selected from development predictions and frozen before the independent test was evaluated.

| Metric | Development, out of fold | Independent test |
|---|---:|---:|
| Precision among decisive Sol grades | 100.00% (4,973/4,973) | 100.00% (601/601) |
| Recall of Sol errors | 56.48% (4,973/8,805) | 57.51% (601/1,045) |
| Share of decisions flagged | 7.89% (7,104/90,000) | 8.48% (848/10,000) |
| Share of flags graded unclear | 30.00% (2,131/7,104) | 29.13% (247/848) |
| Lower 95% Wilson bound on decisive precision | 99.92% | 99.36% |

Decisive Sol grades are mistake and correct. Unclear grades are reported separately. Independent-test recall of Sol errors was 61.94% preflop, 43.95% on the flop, 56.36% on the turn and 35.56% on the river.

## Human review

In an earlier blind review, the author agreed with 32 of the 33 decisions that Sol 6.2 labeled as mistakes. The count uses the 33 decisive author grades. One additional decision received an unsure grade. A mistake label required two matching Sol judgments.

Against 167 saved human grades, 21 of the offline model's 22 flags were graded as mistakes (95.45%). It found 3 of 7 errors on the author's decisions, 16 of 33 on opponent decisions and 2 of 5 in demo controls. The false flag was on an opponent decision.

## Leakage checks

The 84 inputs derive from the acting player's four cards, the visible board, positions, stack sizes, the action and its size, pot amounts, and betting history through that decision. Other players' cards, later board cards, results, player identities and Sol's text are excluded. Player and hand hashes are used for splitting and auditing.

## Negative control

On decisive development grades, average precision (PR-AUC) was 99.80%. With shuffled training labels it fell to 13.74%, with a 16.37% error base rate. The shuffled model flagged 0 of 90,000 development decisions at the frozen threshold and failed the validation gates. The independent test set was excluded from this control.

Development PR-AUC by street was 99.94% preflop, 99.63% flop, 99.72% turn and 97.69% river, measured from the saved out-of-fold predictions.

"""Offline PLO4 decision review from the frozen model."""
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path

from .distill_explanation import judge_rows, judge_spans
from .distill_features import ACTIONS, FEATURE_VERSION, features
from .distill_inference import evaluate
from .critique import Critique
from .distill_facts import project
from .vendor.common import RANK_VALUE


RULE = "distilled-sol-a2"
DATA = Path(__file__).with_name("distilled_model")


@dataclass(frozen=True)
class JudgeCritique(Critique):
    judge_rows: tuple = ()


class ReviewModel:
    def __init__(self, model):
        if model.get("format") != 1 or model.get("feature_version") != FEATURE_VERSION:
            raise ValueError("Incompatible distilled model.")
        if not 0 <= model["threshold"] <= 1:
            raise ValueError("Invalid distilled threshold.")
        self.model = model

    def score(self, facts):
        return evaluate(self.model, self._vector(facts))[0]

    def diagnostics(self, facts):
        """Return the frozen score and signed tree-path contributions for internal diagnostics."""
        return evaluate(self.model, self._vector(facts), explain=True)

    def _vector(self, facts):
        return features(facts, enriched=self.model.get("feature_profile") == "enriched")

    def check(self, event, snap):
        if event.action not in ACTIONS or not snap.hero_cards or len(snap.hero_cards) != 4 or snap.bb <= 0:
            return None
        try:
            facts = project(event, snap)
        except ValueError:
            return None  # The snapshot did not pass the decision-prefix validator.
        return self.judgment(facts)

    def judgment(self, facts):
        action = facts["recorded_hero_action"]
        if action["action"] not in ACTIONS:
            return None
        vector = self._vector(facts)
        score, _ = evaluate(self.model, vector)
        if score <= self.model["threshold"]:
            return None
        rows = judge_rows(facts, vector)
        title = ("EXPERIMENTAL FLAG · DECISION JUDGE" if self.model.get("experimental")
                 else "LIKELY MISTAKE · DECISION JUDGE")
        return JudgeCritique(RULE, title, "", "".join(text for text, _ in judge_spans(rows)), "", judge_rows=rows)


@lru_cache(maxsize=1)
def load():
    filename = DATA / "model.json"
    if not filename.is_file():
        return None
    return ReviewModel(json.loads(filename.read_text(encoding="utf-8")))


def distilled_critique(event, snap):
    if event.action not in ACTIONS:
        return None
    model = load()
    return model.check(event, snap) if model is not None else None


def hide_cheap_entry(position, cards):
    """Suppress display of model flags for selected limps and single-raised calls."""
    ranks = {RANK_VALUE[card[0]] for card in cards}
    if 14 in ranks:
        ranks.add(1)
    return position == "BTN" or any(rank + 1 in ranks and rank + 2 in ranks for rank in ranks)



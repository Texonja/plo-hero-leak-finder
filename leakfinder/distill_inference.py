"""Pure-Python evaluation and per-feature contributions for a frozen tree model."""
import math


def logistic(score):
    if score >= 0:
        return 1.0 / (1.0 + math.exp(-score))
    scaled = math.exp(score)
    return scaled / (1.0 + scaled)


def leaf(node, values, contribution=None):
    while "feature" in node:
        feature = node["feature"]
        value = values[feature]
        left = node["missing_left"] if value is None else value <= node["cut"]
        child = node["left"] if left else node["right"]
        if contribution is not None:
            contribution[feature] += child["value"] - node["value"]
        node = child
    return node["value"]


def evaluate(model, facts, explain=False):
    values = [facts[column] for column in model["features"]]
    parts = [0.0] * len(values) if explain else None
    score = model["bias"]
    for tree in model["trees"]:
        score += leaf(tree, values, parts)
    ranked = (sorted(zip(model["features"], parts), key=lambda pair: (-pair[1], pair[0]))
              if parts is not None else None)
    return logistic(score), ranked


def is_error(model, facts):
    return facts["action"] is not None and evaluate(model, facts)[0] > model["threshold"]

from __future__ import annotations

import numpy as np


class Generator:
    """Base class for entity generators, holding a named RNG stream."""

    def __init__(self, rng: np.random.Generator) -> None:
        self.rng = rng


def weighted_choice(rng: np.random.Generator, weights: dict[str, float]) -> str:
    """Sample a key from a mapping of key -> non-negative weight.

    Weights are normalized, so they need not sum to one. This is the shared
    primitive for calibrated categorical sampling (sex, race, age group, etc.).
    """
    labels = list(weights)
    probs = np.asarray([float(weights[k]) for k in labels], dtype=float)
    if probs.sum() <= 0:
        raise ValueError("weights must contain at least one positive value")
    probs = probs / probs.sum()
    return labels[int(rng.choice(len(labels), p=probs))]

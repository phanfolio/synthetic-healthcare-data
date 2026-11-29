from __future__ import annotations

import pytest
from pydantic import ValidationError

from common.generators.person import AgeGroup, PersonConfig, PersonGenerator
from common.simulation.rng import RNGManager

CONFIG = PersonConfig(
    sex={"F": 0.5, "M": 0.5},
    race={"white": 0.6, "black": 0.2, "hispanic": 0.2},
    age_groups=[
        AgeGroup(label="adult", min=18, max=64, weight=0.8),
        AgeGroup(label="senior", min=65, max=90, weight=0.2),
    ],
)


def _gen(seed: int = 42) -> PersonGenerator:
    rng = RNGManager(seed).stream("person")
    return PersonGenerator(rng, CONFIG, seed=seed)


def test_deterministic():
    assert _gen().person() == _gen().person()


def test_different_seed_differs():
    assert _gen(1).person() != _gen(2).person()


def test_demographics_in_domain():
    gen = _gen(7)
    for _ in range(200):
        d = gen.demographics()
        assert d["sex"] in {"F", "M"}
        assert d["race"] in {"white", "black", "hispanic"}
        assert 18 <= d["age"] <= 90


def test_respects_degenerate_weights():
    cfg = PersonConfig(
        sex={"M": 1.0},
        race={"white": 1.0},
        age_groups=[AgeGroup(label="only", min=20, max=20, weight=1.0)],
    )
    gen = PersonGenerator(RNGManager(1).stream("p"), cfg, seed=1)
    for _ in range(20):
        d = gen.demographics()
        assert d["sex"] == "M"
        assert d["race"] == "white"
        assert d["age"] == 20


def test_person_record_shape():
    p = _gen(3).person()
    assert p["first_name"] and p["last_name"]
    assert p["first_name"].lower() in p["email"]
    assert p["phone"]
    assert set(p) == {"first_name", "last_name", "sex", "race", "age", "email", "phone"}


def test_age_group_rejects_bad_range():
    with pytest.raises(ValidationError):
        AgeGroup(label="bad", min=50, max=40, weight=1.0)

from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator


def _gen(config, seed: int = 1) -> InsuranceGenerator:
    return InsuranceGenerator(RNGManager(seed).stream("insurance"), config)


def test_payers_count_and_ids(config):
    payers = _gen(config).payers()
    assert len(payers) == 2
    assert len({p["payer_id"] for p in payers}) == 2


def test_plans_reference_payers(config):
    gen = _gen(config)
    payers = gen.payers()
    plans = gen.plans()
    payer_ids = {p["payer_id"] for p in payers}
    assert len(plans) == 3
    assert all(p["payer_id"] in payer_ids for p in plans)
    assert len({p["plan_id"] for p in plans}) == 3


def test_deterministic(config):
    assert _gen(config).payers() == _gen(config).payers()
    assert _gen(config).plans() == _gen(config).plans()

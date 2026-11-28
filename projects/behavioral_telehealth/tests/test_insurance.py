from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig, PayerSpec
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator


def _config() -> BehavioralTelehealthConfig:
    return BehavioralTelehealthConfig(
        states=["NY", "CA", "TX"],
        specialties=["Psychiatry", "Addiction Medicine"],
        payers=[
            PayerSpec(name="Aetna", plans=["PPO", "HMO"]),
            PayerSpec(name="BCBS", plans=["PPO"]),
        ],
        num_providers=10,
        num_patients=100,
    )


def _gen(seed: int = 1) -> InsuranceGenerator:
    return InsuranceGenerator(RNGManager(seed).stream("insurance"), _config())


def test_payers_count_and_ids():
    payers = _gen().payers()
    assert len(payers) == 2
    assert len({p["payer_id"] for p in payers}) == 2


def test_plans_reference_payers():
    gen = _gen()
    payers = gen.payers()
    plans = gen.plans()
    payer_ids = {p["payer_id"] for p in payers}
    assert len(plans) == 3  # 2 + 1
    assert all(p["payer_id"] in payer_ids for p in plans)
    assert len({p["plan_id"] for p in plans}) == 3


def test_deterministic():
    assert _gen().payers() == _gen().payers()
    assert _gen().plans() == _gen().plans()

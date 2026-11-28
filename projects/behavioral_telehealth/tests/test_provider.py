from __future__ import annotations

from datetime import date

from common.config.models import SimulationPeriod
from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.config.models import BehavioralTelehealthConfig, PayerSpec
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator
from projects.behavioral_telehealth.generators.provider import ProviderGenerator

PERIOD = SimulationPeriod(start=date(2024, 1, 1), end=date(2024, 12, 31))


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


def _gen(seed: int = 1) -> ProviderGenerator:
    return ProviderGenerator(RNGManager(seed).stream("provider"), _config(), PERIOD, seed=seed)


def test_providers_count_and_unique():
    providers = _gen().providers()
    assert len(providers) == 10
    assert len({p["provider_id"] for p in providers}) == 10
    assert all(p["specialty"] in _config().specialties for p in providers)


def test_licenses_referential_and_valid():
    gen = _gen()
    provider_ids = {p["provider_id"] for p in gen.providers()}
    for lic in gen.licenses():
        assert lic["provider_id"] in provider_ids
        assert lic["state"] in _config().states
        assert lic["effective_date"] < lic["expiration_date"]


def test_network_referential():
    config = _config()
    gen = _gen()
    provider_ids = {p["provider_id"] for p in gen.providers()}
    plans = InsuranceGenerator(RNGManager(2).stream("insurance"), config).plans()
    plan_ids = {p["plan_id"] for p in plans}
    net = gen.network_participation(plans)
    assert net  # non-empty
    for n in net:
        assert n["provider_id"] in provider_ids
        assert n["plan_id"] in plan_ids


def test_deterministic():
    assert _gen().providers() == _gen().providers()
    assert _gen().licenses() == _gen().licenses()

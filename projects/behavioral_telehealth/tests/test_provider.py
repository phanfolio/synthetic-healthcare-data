from __future__ import annotations

from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.insurance import InsuranceGenerator
from projects.behavioral_telehealth.generators.provider import ProviderGenerator


def _gen(config, period, seed: int = 1) -> ProviderGenerator:
    rng = RNGManager(seed)
    return ProviderGenerator(
        config,
        period,
        rng.derive_seed("provider"),
        rng.stream("provider.profile"),
        rng.stream("provider.license"),
        rng.stream("provider.network"),
    )


def test_providers_count_and_unique(config, period):
    providers = _gen(config, period).providers()
    assert len(providers) == 10
    assert len({p["provider_id"] for p in providers}) == 10
    assert all(p["specialty"] in config.specialties for p in providers)


def test_licenses_referential_and_valid(config, period):
    gen = _gen(config, period)
    provider_ids = {p["provider_id"] for p in gen.providers()}
    for lic in gen.licenses():
        assert lic["provider_id"] in provider_ids
        assert lic["state"] in config.states
        assert lic["effective_date"] < lic["expiration_date"]


def test_network_referential(config, period):
    gen = _gen(config, period)
    provider_ids = {p["provider_id"] for p in gen.providers()}
    plans = InsuranceGenerator(RNGManager(2).stream("insurance"), config).plans()
    plan_ids = {p["plan_id"] for p in plans}
    net = gen.network_participation(plans)
    assert net
    for n in net:
        assert n["provider_id"] in provider_ids
        assert n["plan_id"] in plan_ids


def test_deterministic(config, period):
    assert _gen(config, period).providers() == _gen(config, period).providers()
    assert _gen(config, period).licenses() == _gen(config, period).licenses()

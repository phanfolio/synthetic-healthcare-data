from __future__ import annotations

from common.config.models import SeasonalityConfig
from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.patient import PatientGenerator


def _gen(config, period, seed: int = 1) -> PatientGenerator:
    rng = RNGManager(seed)
    return PatientGenerator(
        config,
        period,
        rng.derive_seed("patient"),
        rng.stream("patient.profile"),
        rng.stream("patient.coverage"),
        rng.stream("patient.intake"),
    )


def test_intakes_avoid_zero_factor_month(config, period):
    seasonal = config.model_copy(
        update={
            "seasonality": SeasonalityConfig(monthly_factors=[0.0] + [1.0] * 11, weekend_factor=1.0)
        }
    )
    intakes = _gen(seasonal, period).intakes()
    assert intakes
    for intake in intakes:
        assert intake["referral_date"].month != 1


def test_intakes_without_seasonality(config, period):
    intakes = _gen(config, period).intakes()
    months = {i["referral_date"].month for i in intakes}
    assert len(months) > 1

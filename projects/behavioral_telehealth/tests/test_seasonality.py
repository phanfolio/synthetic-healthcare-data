from __future__ import annotations

from common.config.models import SeasonalityConfig
from common.simulation.rng import RNGManager
from projects.behavioral_telehealth.generators.patient import PatientGenerator


def test_intakes_avoid_zero_factor_month(config, period):
    seasonal = config.model_copy(
        update={
            "seasonality": SeasonalityConfig(monthly_factors=[0.0] + [1.0] * 11, weekend_factor=1.0)
        }
    )
    gen = PatientGenerator(RNGManager(1).stream("patient"), seasonal, period, seed=1)
    intakes = gen.intakes()
    assert intakes
    for intake in intakes:
        assert intake["referral_date"].month != 1


def test_intakes_without_seasonality(config, period):
    gen = PatientGenerator(RNGManager(1).stream("patient"), config, period, seed=1)
    intakes = gen.intakes()
    months = {i["referral_date"].month for i in intakes}
    assert len(months) > 1

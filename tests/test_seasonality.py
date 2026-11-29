from __future__ import annotations

from datetime import date

from common.config.models import SeasonalityConfig
from common.simulation.seasonality import SeasonalityProfile


def test_factor_monthly_and_weekend():
    cfg = SeasonalityConfig(monthly_factors=[2.0] + [1.0] * 11, weekend_factor=0.5)
    profile = SeasonalityProfile(cfg)
    # 2024-01-15 is a Monday.
    assert profile.factor(date(2024, 1, 15)) == 2.0
    # 2024-01-13 is a Saturday.
    assert profile.factor(date(2024, 1, 13)) == 1.0
    # 2024-02-15 is a Thursday (month factor 1.0).
    assert profile.factor(date(2024, 2, 15)) == 1.0


def test_rejects_wrong_monthly_length():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SeasonalityConfig(monthly_factors=[1.0, 2.0])


def test_rejects_negative_monthly_factor():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SeasonalityConfig(monthly_factors=[-1.0] + [1.0] * 11)


def test_rejects_all_zero_monthly_factors():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SeasonalityConfig(monthly_factors=[0.0] * 12)


def test_rejects_negative_weekend_factor():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SeasonalityConfig(monthly_factors=[1.0] * 12, weekend_factor=-0.5)

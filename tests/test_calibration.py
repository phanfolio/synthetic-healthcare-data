from __future__ import annotations

import polars as pl

from common.validation.checks import check_mean_within_tolerance


def test_mean_within_tolerance_passes_and_warns():
    good = pl.DataFrame({"age": [40, 41, 42]})
    assert check_mean_within_tolerance(good, "age", 41.0, 1.0, "patient") == []

    bad = pl.DataFrame({"age": [1, 2, 3]})
    findings = check_mean_within_tolerance(bad, "age", 41.0, 1.0, "patient")
    assert len(findings) == 1
    assert findings[0].level == "warning"


def test_mean_check_handles_missing_column():
    df = pl.DataFrame({"x": [1, 2]})
    assert check_mean_within_tolerance(df, "age", 41.0, 1.0, "patient") == []

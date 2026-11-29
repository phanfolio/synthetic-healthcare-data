from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssumptionTag(str, Enum):
    """Provenance class for a simulation parameter (see assumption registry)."""

    empirical = "empirical"  # sourced from public reference data
    derived = "derived"  # fit from reference distributions
    simplified = "simplified"  # explicit modeling simplification
    hypothetical = "hypothetical"  # invented business policy
    stress = "stress"  # deliberately injected scenario


class Assumption(BaseModel):
    """A single documented simulation assumption/parameter."""

    key: str
    value: Any
    units: str | None = None
    meaning: str | None = None
    provenance: str | None = None
    tag: AssumptionTag
    rationale: str | None = None


class SimulationPeriod(BaseModel):
    """Inclusive simulation date range in a specific time zone."""

    start: date
    end: date
    timezone: str = "America/New_York"

    @field_validator("end")
    @classmethod
    def _end_after_start(cls, v: date, info: Any) -> date:
        start = info.data.get("start")
        if start is not None and v < start:
            raise ValueError("end must be on or after start")
        return v

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


class SeedConfig(BaseModel):
    """Random-seed configuration; master seed fans out into named streams."""

    master: int = 42


class OutputConfig(BaseModel):
    formats: list[str] = Field(default_factory=lambda: ["parquet", "csv"])


#: Known defect types. ``DefectConfig.rates`` keys must be a subset of these.
DEFECT_KEYS = ("duplicate", "missing", "out_of_order", "late_arrival")


class DefectConfig(BaseModel):
    """Defect-injection configuration.

    ``enabled`` is the single on/off switch: when it is ``False`` the ``rates``
    mapping is ignored entirely (even if non-empty), and callers may treat
    ``DefectConfig()`` and ``defects=None`` as the same "no defects" state.
    ``rates`` maps a known defect type to a probability in ``[0, 1]``; unknown
    keys and out-of-range values are rejected rather than silently ignored.
    """

    enabled: bool = False
    rates: dict[str, float] = Field(default_factory=dict)

    @field_validator("rates")
    @classmethod
    def _known_keys(cls, v: dict[str, float]) -> dict[str, float]:
        unknown = set(v) - set(DEFECT_KEYS)
        if unknown:
            raise ValueError(f"unknown defect rate key(s): {sorted(unknown)}")
        for key, prob in v.items():
            if not 0.0 <= prob <= 1.0:
                raise ValueError(f"defect rate {key!r} must be between 0 and 1, got {prob}")
        return v


class SeasonalityConfig(BaseModel):
    """Monthly and weekly demand multipliers for a 12-month seasonal profile."""

    monthly_factors: list[float]
    weekend_factor: float = 1.0

    @field_validator("monthly_factors")
    @classmethod
    def _length_12(cls, v: list[float]) -> list[float]:
        if len(v) != 12:
            raise ValueError("monthly_factors must have exactly 12 entries")
        if any(f < 0 for f in v):
            raise ValueError("monthly_factors must be non-negative")
        if max(v) <= 0:
            raise ValueError("monthly_factors must contain at least one positive value")
        return v

    @field_validator("weekend_factor")
    @classmethod
    def _non_negative(cls, v: float) -> float:
        if v < 0:
            raise ValueError("weekend_factor must be non-negative")
        return v


class ScenarioConfig(BaseModel):
    """A configurable stress scenario that modulates capacity or demand."""

    name: str
    kind: str  # e.g. "staffing_reduction", "provider_shortage"
    magnitude: float = Field(ge=0.0, le=1.0)


class RunConfig(BaseModel):
    """Top-level generation run configuration, loaded from YAML."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    project: str
    seed: SeedConfig = Field(default_factory=SeedConfig)
    simulation_period: SimulationPeriod
    output: OutputConfig = Field(default_factory=OutputConfig)
    defects: DefectConfig = Field(default_factory=DefectConfig)
    scenarios: list[str] = Field(default_factory=list)

from __future__ import annotations

import hashlib
import json
from datetime import date, time
from enum import StrEnum
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssumptionTag(StrEnum):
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
    """A configurable stress scenario that modulates capacity or demand.

    ``kind`` is a free string on the base class, but each project defines a
    subclass with a per-project enum of kinds so an unknown kind fails config
    validation instead of being silently ignored (CO-3).
    """

    name: str
    kind: str  # e.g. "staffing_reduction", "provider_shortage"
    magnitude: float = Field(ge=0.0, le=1.0)


class RunConfig(BaseModel):
    """Top-level generation run configuration, loaded from YAML (legacy)."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    project: str
    seed: SeedConfig = Field(default_factory=SeedConfig)
    simulation_period: SimulationPeriod
    output: OutputConfig = Field(default_factory=OutputConfig)
    defects: DefectConfig = Field(default_factory=DefectConfig)
    scenarios: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# ADR-011: one run configuration model and one CLI


class ScenarioSpec(BaseModel):
    """A dated scenario window applied by the engine (PLAN §6 scenarios).

    ``kind`` is validated per project by the project's engine/model code; the
    base spec stays a string so common tooling can pass scenarios through.
    ``start > through_day`` overlays are allowed without config-change flags
    (they activate in the future; ADR-004).
    """

    name: str
    kind: str
    start: date
    end: date | None = None
    magnitude: float = Field(default=0.15, ge=0.0, le=1.0)
    targets: dict[str, str] = Field(default_factory=dict)

    def active_on(self, day: date) -> bool:
        if day < self.start:
            return False
        return self.end is None or day <= self.end


class SimulationRunConfig(BaseModel):
    """Engine simulation window (business days in ``home_timezone``)."""

    start_date: date
    home_timezone: str = "America/New_York"
    warmup_days: int = Field(default=0, ge=0)


class ExtractRunConfig(BaseModel):
    """Batch extraction settings (ADR-005, §5.1)."""

    cutoff_local: str = "02:00"
    snapshot_weekday: int = Field(default=6, ge=0, le=6)  # 6 = Sunday
    formats: list[str] = Field(default_factory=lambda: ["native", "parquet"])


class CheckpointRunConfig(BaseModel):
    """Checkpoint cadence and retention (ADR-004)."""

    every_days: int = Field(default=1, ge=1)
    retain_daily: int = Field(default=14, ge=0)
    retain_month_end: bool = True


class OutputRunConfig(BaseModel):
    """Output root; may be a local path or a URL (D-7)."""

    root: str = "outputs"


class DefectsRunConfig(BaseModel):
    """Per-run defect injection settings (ADR-012).

    ``rates`` covers the per-entity §5.6.1 types; ``schema_drift`` schedules
    drift activations (add/rename/widen from a given batch); the batch-level
    knobs drive partial deliveries and replays through the control records.
    ``variant_maps`` feeds ``inconsistent_category`` (per-field spellings).
    """

    enabled: bool = False
    rates: dict[str, float] = Field(default_factory=dict)
    variant_maps: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    schema_drift: list[dict[str, Any]] = Field(default_factory=list)
    partial_batch_rate: float = Field(default=0.0, ge=0.0, le=1.0)
    replay_rate: float = Field(default=0.0, ge=0.0, le=1.0)


class ProjectRunConfig(BaseModel):
    """The one run configuration model (ADR-011), loaded from ``run.yaml``.

    Model parameters stay in ``config/default.yaml`` (``model_yaml`` path);
    this file pins the run identity: seed, window, extract, output, defects
    and scenarios. ``config_hash`` covers everything that changes generated
    content and guards checkpoint resumes (ADR-004).
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    project: str
    seed: int = 42
    model_yaml: str = Field(alias="model_config")
    simulation: SimulationRunConfig
    extract: ExtractRunConfig = Field(default_factory=ExtractRunConfig)
    output: OutputRunConfig = Field(default_factory=OutputRunConfig)
    checkpoint: CheckpointRunConfig = Field(default_factory=CheckpointRunConfig)
    defects: DefectsRunConfig = Field(default_factory=DefectsRunConfig)
    scenarios: list[ScenarioSpec] = Field(default_factory=list)
    #: ``<PROJ>`` batch-id prefix (HS, BT, ...); defaults to the project slug's
    #: initials uppercased.
    batch_prefix: str | None = None

    @classmethod
    def from_yaml(cls, path: Path | str) -> ProjectRunConfig:
        data = yaml.safe_load(Path(path).read_text())
        return cls.model_validate(data)

    @property
    def prefix(self) -> str:
        if self.batch_prefix:
            return self.batch_prefix
        return "".join(part[0] for part in self.project.split("_")).upper()

    @property
    def cutoff_time(self) -> time:
        hour_str, _, minute_str = self.extract.cutoff_local.partition(":")
        return time(int(hour_str), int(minute_str))

    def config_hash(self) -> str:
        payload = self.model_dump(mode="json", by_alias=True)
        canonical = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def active_scenarios(self, day: date) -> list[ScenarioSpec]:
        return [s for s in self.scenarios if s.active_on(day)]

    def snapshot_day(self, day: date) -> bool:
        """Whether ``day`` is a snapshot-cadence delivery day (plus day 0)."""
        return day.weekday() == self.extract.snapshot_weekday

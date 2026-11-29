"""Hospital engine model: org, population, state stores (PLAN M3-1, M3-2).

Per-event state lives as plain dict stores in ``SimState.meta`` (JSON-native:
instants are epoch microseconds, so checkpoints need no dtype gymnastics and
lookups are O(1)). The one structure that grows without bound — the patient
registry — syncs to a Parquet state table at checkpoint time via the
project's ``sync_state``/``revive_state`` hooks (ADR-004).
"""

from __future__ import annotations

from typing import Any

from common.generators.person import PersonConfig, PersonGenerator
from common.simulation.rng import RNGManager
from common.utilities.ids import IdAllocator

from ..catalog import ID_PREFIXES

# ---------------------------------------------------------------------------
# State store names (all dict/list stores inside SimState.meta)

ENC = "enc"  # open encounters: encounter_id -> row
BEDS = "beds"  # bed status: bed_id -> row
BED_QUEUE = "bed_queue"  # list of open bed requests
SPACES = "spaces"  # facility_id -> {space_id -> row}
EVS = "evs"  # list of open cleaning requests
PATIENTS = "patients"  # registry: patient_id -> row (synced to Parquet)
PLANS = "plans"  # encounter_id -> discharge plan row
BARRIERS = "barriers"  # barrier_id -> row
ELECTIVES = "electives"  # case_id -> row
ROSTER = "roster"  # list of published planned shifts
WORKED = "worked"  # list of today's worked shifts
OT_WEEK = "ot_week"  # "employee|week" -> ot hours
STAFFED = "staffed_beds"  # department_id -> staffed bed count

#: meta keys excluded from checkpoint meta.json (carried by Parquet tables).
HEAVY_KEYS = [PATIENTS]

PATIENTS_TABLE = "patients_registry"  # Parquet state table for the registry

_PATIENT_REGISTRY_SCHEMA = {
    "patient_id": str,
    "home_facility_id": str,
    "first_seen_us": int,
    "last_discharge_us": int,
    "admit_count": int,
    "dx_group": str,
    "readmit_hazard_mult": float,
}


def ensure_state_stores(state: Any) -> None:
    """Create every dict store (idempotent)."""
    meta = state.meta
    meta.setdefault(ENC, {})
    meta.setdefault(BEDS, {})
    meta.setdefault(BED_QUEUE, [])
    meta.setdefault(SPACES, {})
    meta.setdefault(EVS, [])
    meta.setdefault(PATIENTS, {})
    meta.setdefault(PLANS, {})
    meta.setdefault(BARRIERS, {})
    meta.setdefault(ELECTIVES, {})
    meta.setdefault(ROSTER, [])
    meta.setdefault(WORKED, [])
    meta.setdefault(OT_WEEK, {})
    meta.setdefault(STAFFED, {})


# ---------------------------------------------------------------------------
# Registry <-> Parquet sync (the only unbounded store; ADR-004)


def sync_state(state: Any) -> None:
    """Materialize heavy meta stores into Parquet state tables.

    The store is *popped* from meta so checkpoint meta.json stays small; the
    runner brackets the checkpoint write with :func:`revive_state`.
    """
    import polars as pl

    registry: dict[str, dict[str, Any]] = state.meta.pop(PATIENTS, {})
    rows = [
        {
            "patient_id": pid,
            "home_facility_id": row.get("home_facility_id", ""),
            "first_seen_us": int(row.get("first_seen_us", 0)),
            "last_discharge_us": int(row.get("last_discharge_us", 0)),
            "admit_count": int(row.get("admit_count", 0)),
            "dx_group": row.get("dx_group", ""),
            "readmit_hazard_mult": float(row.get("readmit_hazard_mult", 1.0)),
        }
        for pid, row in registry.items()
    ]
    state.set_table(
        PATIENTS_TABLE,
        pl.DataFrame(
            rows,
            schema={
                "patient_id": pl.Utf8,
                "home_facility_id": pl.Utf8,
                "first_seen_us": pl.Int64,
                "last_discharge_us": pl.Int64,
                "admit_count": pl.Int32,
                "dx_group": pl.Utf8,
                "readmit_hazard_mult": pl.Float64,
            },
        ),
    )


def revive_state(state: Any) -> None:
    """Reload heavy stores from their Parquet state tables."""
    table = state.tables.get(PATIENTS_TABLE)
    registry: dict[str, dict[str, Any]] = {}
    if table is not None and table.height:
        for row in table.to_dicts():
            registry[row["patient_id"]] = {
                "home_facility_id": row["home_facility_id"],
                "first_seen_us": int(row["first_seen_us"]),
                "last_discharge_us": int(row["last_discharge_us"]),
                "admit_count": int(row["admit_count"]),
                "dx_group": row["dx_group"],
                "readmit_hazard_mult": float(row["readmit_hazard_mult"]),
            }
    state.meta[PATIENTS] = registry


# ---------------------------------------------------------------------------
# Population (M3-2): patients created on demand by the arrival process


class Population:
    """Creates patients on demand; returning patients come from the registry."""

    def __init__(self, config: dict[str, Any], rng: RNGManager) -> None:
        person_cfg = PersonConfig.model_validate(config["demographics"])
        # Pools are built once from a derived seed (ADR-003 Faker rule).
        self.people = PersonGenerator(
            rng.keyed("hs.person.pools"), person_cfg, rng.derive_seed("faker.person_pools")
        )

    def new_patient(self, ctx: Any, facility_id: str) -> dict[str, Any]:
        patient_id = IdAllocator(ctx.state.counters, "patient", ID_PREFIXES["patient"]).next_id()
        gen = ctx.keyed("hs.patient.demo", patient_id)
        sex = _weighted(gen, self.people.config.sex)
        race = _weighted(gen, self.people.config.race)
        weights = {g.label: g.weight for g in self.people.config.age_groups}
        label = _weighted(gen, weights)
        group = next(g for g in self.people.config.age_groups if g.label == label)
        age = int(gen.integers(group.min, group.max + 1))
        first_pool = self.people._first_male if sex == "M" else self.people._first_female
        first = str(first_pool[int(gen.integers(len(first_pool)))])
        last = str(self.people._last[int(gen.integers(len(self.people._last)))])
        mrn = f"MRN{int(gen.integers(10**7, 10**8))}"
        zip_code = f"{int(gen.integers(60000, 62999))}"
        now_us = ctx.now_us
        record = {
            "patient_id": patient_id,
            "mrn": mrn,
            "first_name": first,
            "last_name": last,
            "sex": sex,
            "race": race,
            "age": age,
            "state": "IL",
            "zip": zip_code,
            "home_facility_id": facility_id,
            "source_created_at": _dt(now_us),
            "source_updated_at": _dt(now_us),
        }
        ctx.state.meta[PATIENTS][patient_id] = {
            "home_facility_id": facility_id,
            "first_seen_us": now_us,
            "last_discharge_us": 0,
            "admit_count": 0,
            "dx_group": "",
            "readmit_hazard_mult": round(float(gen.gamma(2.0, 0.5)), 6),
        }

        return record


def _weighted(gen: Any, weights: dict[str, float]) -> str:
    names = list(weights)
    probs = _normalized([weights[n] for n in names])
    return str(names[int(gen.choice(len(names), p=probs))])


def _normalized(probs: list[float]) -> list[float]:
    total = sum(probs)
    return [p / total for p in probs]


def _dt(us: int):
    from datetime import UTC, datetime

    return datetime.fromtimestamp(us / 1_000_000, tz=UTC)


# ---------------------------------------------------------------------------
# Org construction (M3-1) — see catalog_rows.build_day0_rows


class HospitalOrg:
    """Builds the static organization from config; cached in state.meta."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config

    def build(self) -> dict[str, list[dict[str, Any]]]:
        from .catalog_rows import build_day0_rows

        return build_day0_rows(self.config)

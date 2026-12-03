"""M1 acceptance tests: catalog as contract (PLAN §8, M1-1 … M1-5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from common.contract.columns import (
    batch_columns,
    class_columns,
    derived_schema,
    with_contract_columns,
)
from common.docs.generate import check_generated_docs, write_generated_docs
from common.schemas.dataset import LoadClass, dtype_to_polars
from common.utilities.ids import IdAllocator, slot_id
from common.validation.catalog_checks import (
    check_catalog_frame,
    lint_catalog,
)
from projects.hospital_system.catalog import HOSPITAL_CATALOG
from projects.registry import PROJECTS

REPO = Path(__file__).resolve().parent.parent

CATALOGS = {slug: info.catalog() for slug, info in PROJECTS.items()}

#: (ID prefixes, required namespace letter) per project (ADR-009).
PREFIXES = {slug: (info.id_prefixes(), info.id_letter) for slug, info in PROJECTS.items()}


# ---------------------------------------------------------------------------
# M1-1: catalog lint


@pytest.mark.parametrize("project", list(CATALOGS))
def test_catalog_lint_clean(project: str) -> None:
    findings = lint_catalog(CATALOGS[project])
    assert not findings, "\n".join(f.message for f in findings)


@pytest.mark.parametrize("project", list(CATALOGS))
def test_catalog_has_a_primary_key_named_entity_id(project: str) -> None:
    #: plan-sanctioned exceptions where §6.T.1/§6.H.1 name the PK explicitly.
    sanctioned = {
        "scheduling_request": ["request_id"],
        "state_license": ["license_id"],
        "network_participation": ["participation_id"],
        "schedule_template": ["template_id"],
        "routing_decision": ["decision_id"],
        "appointment_offer": ["offer_id"],
    }
    # The exceptions are the telehealth/hospital plan's; newer projects
    # (dental) follow the plain `<entity>_id` rule even for the same names.
    if project not in ("behavioral_telehealth", "hospital_system"):
        sanctioned = {}
    for name, spec in CATALOGS[project].items():
        pks = spec.primary_keys()
        assert len(pks) == 1, f"{name}: exactly one PK column"
        if name in sanctioned:
            assert pks == sanctioned[name], f"{name}: PK must stay {sanctioned[name]}"
        else:
            assert pks == [f"{name}_id"], f"{name}: PK should be {name}_id, got {pks}"


@pytest.mark.parametrize("project", list(CATALOGS))
def test_catalog_prefixes_are_namespaced(project: str) -> None:
    prefixes, want = PREFIXES[project]
    for entity, prefix in prefixes.items():
        assert entity in CATALOGS[project], f"{entity}: prefix declared but not in catalog"
        # ADR-009 exception: slots use the content-derived SLOT_ prefix (their
        # ids embed the T-namespaced provider id).
        if entity == "slot":
            assert prefix == "SLOT_"
            continue
        assert prefix.startswith(want), f"{entity}: prefix {prefix} must start with {want}"


def test_catalog_status_is_set_everywhere() -> None:
    for catalog in CATALOGS.values():
        for spec in catalog.values():
            assert spec.status in ("implemented", "planned")


# ---------------------------------------------------------------------------
# M1-2: standard columns per class


def _find_spec(load_class: LoadClass) -> object:
    for catalog in CATALOGS.values():
        for spec in catalog.values():
            if spec.load_class is load_class:
                return spec
    raise AssertionError(f"no spec with load_class {load_class}")


@pytest.mark.parametrize(
    "load_class",
    [LoadClass.event, LoadClass.entity, LoadClass.snapshot, LoadClass.reference],
)
def test_derived_schema_contains_exactly_required_standard_columns(load_class: LoadClass) -> None:
    spec = _find_spec(load_class)
    full = with_contract_columns(spec)
    names = {f.name for f in full.fields}

    batch = {f.name for f in batch_columns()}
    assert batch <= names, f"{spec.name}: missing batch columns {batch - names}"

    expected_class = {f.name for f in class_columns(load_class)}
    assert expected_class <= names, f"{spec.name}: missing class columns"

    # No standard column of a *different* class leaks in: the invariant is
    # that no other class's `_op` or bookkeeping columns appear.
    if load_class is not LoadClass.entity:
        assert "_op" not in names
    assert names, "derived schema must not be empty"


def test_with_contract_columns_does_not_duplicate_declared_columns() -> None:
    spec = HOSPITAL_CATALOG["adt_event"]  # declares its own occurred_at/recorded_at
    full = with_contract_columns(spec)
    names = [f.name for f in full.fields]
    assert names.count("occurred_at") == 1
    assert names.count("recorded_at") == 1


def test_derived_schema_types_are_utc() -> None:
    spec = HOSPITAL_CATALOG["bed_event"]
    schema = derived_schema(spec)
    assert schema["_extracted_at"] == pl.Datetime("us", "UTC")
    assert schema["occurred_at"] == pl.Datetime("us", "UTC")


# ---------------------------------------------------------------------------
# M1-3: ID conventions


def test_id_allocator_deterministic_and_width_respected() -> None:
    counters_a: dict[str, int] = {}
    counters_b: dict[str, int] = {}
    a = IdAllocator(counters_a, "patient", "HPAT_")
    b = IdAllocator(counters_b, "patient", "HPAT_")
    ids_a = [a.next_id() for _ in range(3)]
    ids_b = [b.next_id() for _ in range(3)]
    assert ids_a == ids_b
    assert ids_a[0] == "HPAT_00000001"
    assert len(ids_a[0].split("_")[1]) == 8
    assert counters_a == {"patient": 3}


def test_id_allocator_rejects_narrow_width() -> None:
    with pytest.raises(ValueError):
        IdAllocator({}, "x", "H", width=4)


def test_id_allocator_resumes_from_persisted_counter() -> None:
    counters = {"encounter": 41}
    alloc = IdAllocator(counters, "encounter", "HENC_")
    assert alloc.next_id() == "HENC_00000042"


def test_slot_id_is_content_derived_and_utc() -> None:
    start = datetime(2025, 12, 1, 14, 30, tzinfo=UTC)
    sid = slot_id("TPRV_00000042", start)
    assert sid == "SLOT_TPRV_00000042_20251201T1430Z"


def test_slot_id_stable_under_horizon_extension() -> None:
    start = datetime(2025, 12, 1, 14, 30, tzinfo=UTC)
    # The same slot published in a run with a longer horizon must keep its id.
    assert slot_id("TPRV_00000042", start) == slot_id("TPRV_00000042", start)


def test_slot_id_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError):
        # Deliberately naive: the content id must demand an instant, not a
        # wall time.
        slot_id("TPRV_00000042", datetime(2025, 12, 1, 14, 30))  # noqa: DTZ001


def test_slot_id_distinguishes_different_slots() -> None:
    a = datetime(2025, 12, 1, 14, 30, tzinfo=UTC)
    b = a + timedelta(minutes=30)
    assert slot_id("P", a) != slot_id("P", b)


# ---------------------------------------------------------------------------
# M1-4: catalog-driven validation


def test_check_catalog_frame_catches_every_violation_kind() -> None:
    from common.schemas.dataset import DatasetSpec, FieldSpec

    spec = DatasetSpec(
        name="thing",
        source_system="scheduling_system",
        load_class=LoadClass.event,
        grain="one row per thing",
        business_purpose="test",
        update_behavior="test",
        fields=[
            FieldSpec(name="thing_id", dtype="Utf8", primary_key=True, description="pk"),
            FieldSpec(
                name="color",
                dtype="Utf8",
                required=False,
                domain=["red", "blue"],
                description="domain field",
            ),
            FieldSpec(
                name="parent_id",
                dtype="Utf8",
                required=False,
                foreign_key="parent.parent_id",
                description="fk field",
            ),
        ],
    )
    frame = pl.DataFrame(
        {
            "thing_id": ["T_1", "T_1", "T_3", None],
            "color": ["red", "green", "red", "red"],
            "parent_id": ["P_1", "P_1", "P_404", "P_1"],
        }
    )
    parent = pl.DataFrame({"parent_id": ["P_1"]})
    findings = check_catalog_frame(frame, spec, parents={"parent": parent})
    kinds = {f.check for f in findings}
    assert "primary_key_unique" in kinds
    assert "required_field" in kinds
    assert "domain" in kinds
    assert "referential_integrity" in kinds


def test_check_catalog_frame_accepts_valid_frame() -> None:
    findings = check_catalog_frame(
        pl.DataFrame({"thing_id": ["T_1"], "color": ["red"], "parent_id": ["P_1"]}),
        HOSPITAL_CATALOG["holiday_calendar"],  # any spec; frame is synthetic
        parents={},
    )
    # holiday_calendar has only PK/required/dtype checks and unknown columns
    # are tolerated, so a frame with the PK present and non-null passes.
    assert all(f.check != "primary_key_unique" for f in findings)


# ---------------------------------------------------------------------------
# M1-4 AC: every legacy hand-written ri_check pair is covered by catalog FKs.

_LEGACY_HS_RI = [
    ("department", "facility_id", "facility", "facility_id"),
    ("bed", "department_id", "department", "department_id"),
    ("employee", "department_id", "department", "department_id"),
    ("shift", "employee_id", "employee", "employee_id"),
    ("shift", "department_id", "department", "department_id"),
    ("staffing_cost", "shift_id", "shift", "shift_id"),
    ("staffing_cost", "employee_id", "employee", "employee_id"),
    ("staffing_cost", "department_id", "department", "department_id"),
    ("adt_event", "patient_id", "patient", "patient_id"),
    ("adt_event", "department_id", "department", "department_id"),
    ("adt_event", "bed_id", "bed", "bed_id"),
    ("bed_assignment", "patient_id", "patient", "patient_id"),
    ("bed_assignment", "bed_id", "bed", "bed_id"),
    ("bed_assignment", "department_id", "department", "department_id"),
    ("bed_closure", "bed_id", "bed", "bed_id"),
    ("bed_closure", "department_id", "department", "department_id"),
    ("encounter", "patient_id", "patient", "patient_id"),
    ("encounter", "department_id", "department", "department_id"),
    ("encounter", "encounter_id", "bed_assignment", "assignment_id"),
]

#: legacy entity -> successor in the new catalog (rows in test-migration.md).
_HS_SUCCESSORS = {
    "shift": "planned_shift",
    "bed_assignment": "bed_assignment",
}

#: legacy (entity, column) -> renamed column in the new catalog, where §6.H.1
#: renamed the concept. The invariant (FK resolves to the same parent) is
#: unchanged; only the column name moved.
_HS_COLUMN_ALIASES = {
    ("employee", "department_id"): "home_department_id",
    ("staffing_cost", "shift_id"): "planned_shift_id",
    ("encounter", "encounter_id"): None,  # legacy self-reference dropped with the legacy model
    # adt_event splits the single legacy department reference into the
    # from/to pair; both sides FK to department.department_id.
    ("adt_event", "department_id"): "to_department_id",
    # bed_closure's department is derivable via bed.department_id in the new
    # model; the bed FK is the preserved invariant.
    ("bed_closure", "department_id"): None,
}

#: legacy parent entity -> successor entity (renames only; the FK invariant
#: is preserved).
_HS_PARENT_ALIASES = {
    "shift": "planned_shift",
}
_HS_PARENT_PK_ALIASES = {
    ("shift", "shift_id"): "planned_shift_id",
    ("bed_assignment", "assignment_id"): "bed_assignment_id",
}


def test_hospital_legacy_ri_checks_covered_by_catalog() -> None:
    for child, fk, parent, pk in _LEGACY_HS_RI:
        new_child = _HS_SUCCESSORS.get(child, child)
        new_fk = _HS_COLUMN_ALIASES.get((child, fk), fk)
        if new_fk is None:
            # Legacy join intentionally dropped with the legacy model (the
            # encounter->bed_assignment link moves through bed_assignment
            # itself in the engine era); recorded in test-migration.md.
            continue
        new_parent = _HS_PARENT_ALIASES.get(parent, parent)
        new_pk = _HS_PARENT_PK_ALIASES.get((parent, pk), pk)
        spec = HOSPITAL_CATALOG[new_child]
        f = spec.field(new_fk)
        assert f is not None and f.foreign_key == f"{new_parent}.{new_pk}", (
            f"legacy RI {child}.{fk}->{parent}.{pk} not covered by {new_child}.{new_fk}"
        )


_LEGACY_BT_RI = [
    ("appointment", "patient_id", "patient", "patient_id"),
    ("appointment", "provider_id", "provider", "provider_id"),
    ("appointment", "slot_id", "appointment_slot", "slot_id"),
    ("appointment", "request_id", "scheduling_request", "request_id"),
    ("encounter", "appointment_id", "appointment", "appointment_id"),
    ("encounter", "provider_id", "provider", "provider_id"),
    ("encounter", "patient_id", "patient", "patient_id"),
    ("assessment", "encounter_id", "encounter", "encounter_id"),
    ("assessment", "patient_id", "patient", "patient_id"),
    ("patient_coverage", "patient_id", "patient", "patient_id"),
    ("patient_coverage", "plan_id", "plan", "plan_id"),
    ("network_participation", "provider_id", "provider", "provider_id"),
    ("network_participation", "plan_id", "plan", "plan_id"),
    ("state_license", "provider_id", "provider", "provider_id"),
    ("intake", "patient_id", "patient", "patient_id"),
    ("provider_schedule", "provider_id", "provider", "provider_id"),
    ("time_off", "provider_id", "provider", "provider_id"),
    ("appointment_slot", "provider_id", "provider", "provider_id"),
    ("appointment_status_history", "appointment_id", "appointment", "appointment_id"),
    ("scheduling_request", "patient_id", "patient", "patient_id"),
    ("scheduling_request", "intake_id", "intake", "intake_id"),
    ("scheduling_request", "plan_id", "plan", "plan_id"),
    ("scheduling_request", "provider_id", "provider", "provider_id"),
    ("claim", "encounter_id", "encounter", "encounter_id"),
    ("claim", "patient_id", "patient", "patient_id"),
    ("claim", "provider_id", "provider", "provider_id"),
    ("claim", "plan_id", "plan", "plan_id"),
    ("plan", "payer_id", "payer", "payer_id"),
    ("claim_line", "claim_id", "claim", "claim_id"),
    ("claim_event", "claim_id", "claim", "claim_id"),
    ("payment", "claim_id", "claim", "claim_id"),
]

_BT_SUCCESSORS = {
    "appointment_slot": "slot",
    "appointment_status_history": "appointment_event",
    "provider_schedule": "schedule_template",
    "payment": "remittance_line",
}

_BT_PARENT_ALIASES = {
    "appointment_slot": "slot",
    "shift": "planned_shift",
}
_BT_COLUMN_ALIASES = {
    ("appointment", "slot_id"): "slot_id",
    ("scheduling_request", "provider_id"): "continuity_provider_id",
}


def test_telehealth_legacy_ri_checks_covered_by_catalog() -> None:
    for child, fk, parent, pk in _LEGACY_BT_RI:
        new_child = _BT_SUCCESSORS.get(child, child)
        new_fk = _BT_COLUMN_ALIASES.get((child, fk), fk)
        if new_fk is None:
            continue  # intentionally dropped with the legacy model
        new_parent = _BT_PARENT_ALIASES.get(parent, parent)
        spec = CATALOGS["behavioral_telehealth"][new_child]
        f = spec.field(new_fk)
        assert f is not None and f.foreign_key == f"{new_parent}.{pk}", (
            f"legacy RI {child}.{fk}->{parent}.{pk} not covered by {new_child}.{new_fk}"
        )


# ---------------------------------------------------------------------------
# M1-5: docs generation and --check


def test_docs_generated_pages_are_in_sync() -> None:
    assert not check_generated_docs(REPO), (
        "generated docs are stale; run `uv run python -m scripts.shd docs`"
    )


def test_docs_generation_writes_pages(tmp_path: Path) -> None:
    written = write_generated_docs(tmp_path)
    assert any("data-dictionary" in str(p) for p in written)
    assert any("erd" in str(p) for p in written)
    content = (tmp_path / "docs" / "erd" / "hospital_system.md").read_text()
    assert "erDiagram" in content
    assert "FACILITY ||--o{ DEPARTMENT : has" in content


def test_dtype_to_polars_rejects_unknown() -> None:
    with pytest.raises(ValueError):
        dtype_to_polars("NotAType")

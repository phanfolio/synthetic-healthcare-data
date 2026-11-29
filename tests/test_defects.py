from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from common.config.models import DefectConfig
from common.exporters.defects import DefectInjector
from common.simulation.rng import RNGManager


def _records():
    return [{"id": i, "name": f"n{i}"} for i in range(100)]


def _records_with_time():
    # Deliberately naive: exercises the injector's naive-datetime path.
    base = datetime(2024, 1, 1, 8, 0, 0)  # noqa: DTZ001
    return [
        {"id": i, "name": f"n{i}", "recorded_at": base + timedelta(minutes=i)} for i in range(100)
    ]


def _details(m: dict) -> dict:
    """Type-specific manifest fields live in the canonical ``details`` JSON."""
    return json.loads(m["details"]) if m["details"] else {}


def _replay(clean: list[dict], manifest: list[dict]) -> list[dict]:
    """Rebuild the defective records from clean records + a manifest."""
    recs = [dict(r) for r in clean]
    pos = {i: i for i in range(len(recs))}
    for m in sorted(manifest, key=lambda r: r["defect_id"]):
        t = m["defect_type"]
        d = _details(m)
        if t == "duplicate":
            src = pos[d["duplicate_of"]]
            recs.append(dict(recs[src]))
            pos[m["row_key"]] = len(recs) - 1
        elif t == "missing":
            recs[pos[m["row_key"]]][m["column"]] = None
        elif t == "late_arrival":
            p = pos[m["row_key"]]
            recs[p][m["column"]] = DefectInjector._shift(recs[p][m["column"]], d["delay_hours"])
        elif t == "out_of_order":
            a = pos[m["row_key"]]
            b = pos[d["swapped_with"]]
            recs[a], recs[b] = recs[b], recs[a]
            pos[m["row_key"]], pos[d["swapped_with"]] = b, a
    return recs


def test_no_defects_when_rates_empty():
    injector = DefectInjector(RNGManager(1).stream("defects"), {})
    records, manifest = injector.inject(_records(), "patient", ["name"])
    assert records == _records()
    assert manifest == []


def test_duplicate_injects_and_manifests():
    injector = DefectInjector(RNGManager(1).stream("defects"), {"duplicate": 0.1})
    records, manifest = injector.inject(_records(), "patient", ["name"])
    assert len(records) > 100
    dups = [m for m in manifest if m["defect_type"] == "duplicate"]
    assert len(dups) == len(records) - 100
    assert all(m["entity"] == "patient" for m in dups)
    assert all(_details(m)["duplicate_of"] is not None for m in dups)


def test_missing_injects_nulls():
    injector = DefectInjector(RNGManager(1).stream("defects"), {"missing": 0.5})
    records, manifest = injector.inject(_records(), "patient", ["name"])
    missing = [m for m in manifest if m["defect_type"] == "missing"]
    assert missing
    for m in missing:
        assert m["original_value"] is not None
        assert m["injected_value"] is None
        assert records[m["row_key"]][m["column"]] is None


def test_out_of_order_swaps_adjacent():
    injector = DefectInjector(RNGManager(1).stream("defects"), {"out_of_order": 1.0})
    original = _records()
    records, manifest = injector.inject(_records(), "adt_event", None)
    assert records != original
    assert all(m["defect_type"] == "out_of_order" for m in manifest)
    for m in manifest:
        d = _details(m)
        assert d["target_position"] == d["source_position"] + 1


def test_deterministic():
    a = DefectInjector(RNGManager(1).stream("defects"), {"duplicate": 0.1, "missing": 0.2})
    b = DefectInjector(RNGManager(1).stream("defects"), {"duplicate": 0.1, "missing": 0.2})
    ra, ma = a.inject(_records(), "patient", ["name"])
    rb, mb = b.inject(_records(), "patient", ["name"])
    assert ra == rb
    assert ma == mb


def test_output_records_have_clean_schema():
    injector = DefectInjector(RNGManager(1).stream("defects"), {"duplicate": 0.2, "missing": 0.2})
    records, _ = injector.inject(_records(), "patient", ["name"])
    for rec in records:
        assert "_row_id" not in rec


@pytest.mark.parametrize("seed", [1, 2, 3, 42])
@pytest.mark.parametrize(
    "rates",
    [
        {"duplicate": 0.2, "missing": 0.2, "out_of_order": 0.2},
        {"duplicate": 0.3, "missing": 0.1, "out_of_order": 0.4, "late_arrival": 0.3},
        {"missing": 0.9, "out_of_order": 0.5},
    ],
)
def test_manifest_replay_reproduces_records(seed, rates):
    injector = DefectInjector(RNGManager(seed).stream("defects"), rates)
    clean = _records_with_time()
    injected, manifest = injector.inject(clean, "adt_event", ["name", "recorded_at"])
    assert _replay(clean, manifest) == injected


def test_invalid_defect_rate_raises():
    with pytest.raises(ValidationError):
        DefectConfig(enabled=True, rates={"duplicates": 0.1})
    with pytest.raises(ValidationError):
        DefectConfig(enabled=True, rates={"duplicate": 1.5})
    with pytest.raises(ValidationError):
        DefectConfig(enabled=True, rates={"missing": -0.1})
    # Valid rates are accepted.
    assert DefectConfig(enabled=True, rates={"duplicate": 0.1, "late_arrival": 0.05}).rates


def test_late_arrival_shifts_recorded_at_forward():
    injector = DefectInjector(
        RNGManager(1).stream("defects"),
        {"late_arrival": 1.0},
        late_arrival_min_hours=2.0,
        late_arrival_max_hours=2.0,
    )
    records, manifest = injector.inject(_records_with_time(), "adt_event", None)
    late = [m for m in manifest if m["defect_type"] == "late_arrival"]
    assert len(late) == len(records)
    for m in late:
        assert m["column"] == "recorded_at"
        assert _details(m)["delay_hours"] == 2.0
        shifted = datetime.fromisoformat(m["injected_value"]) - datetime.fromisoformat(
            m["original_value"]
        )
        assert shifted == timedelta(hours=2)


def test_late_arrival_ignores_missing_column():
    injector = DefectInjector(
        RNGManager(1).stream("defects"),
        {"late_arrival": 1.0},
        late_arrival_min_hours=2.0,
        late_arrival_max_hours=2.0,
    )
    _, manifest = injector.inject(_records(), "patient", ["name"])
    assert [m for m in manifest if m["defect_type"] == "late_arrival"] == []

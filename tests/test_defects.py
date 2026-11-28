from __future__ import annotations

from common.exporters.defects import DefectInjector
from common.simulation.rng import RNGManager


def _records():
    return [{"id": i, "name": f"n{i}"} for i in range(100)]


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


def test_missing_injects_nulls():
    injector = DefectInjector(RNGManager(1).stream("defects"), {"missing": 0.5})
    records, manifest = injector.inject(_records(), "patient", ["name"])
    missing = [m for m in manifest if m["defect_type"] == "missing"]
    assert missing
    for m in missing:
        assert records[m["source_index"]][m["column"]] is None


def test_out_of_order_swaps_adjacent():
    injector = DefectInjector(RNGManager(1).stream("defects"), {"out_of_order": 1.0})
    original = _records()
    records, manifest = injector.inject(_records(), "adt_event", None)
    # With rate 1.0 every adjacent pair index is swapped at least once.
    assert records != original
    assert all(m["defect_type"] == "out_of_order" for m in manifest)


def test_deterministic():
    a = DefectInjector(RNGManager(1).stream("defects"), {"duplicate": 0.1, "missing": 0.2})
    b = DefectInjector(RNGManager(1).stream("defects"), {"duplicate": 0.1, "missing": 0.2})
    ra, ma = a.inject(_records(), "patient", ["name"])
    rb, mb = b.inject(_records(), "patient", ["name"])
    assert ra == rb
    assert ma == mb

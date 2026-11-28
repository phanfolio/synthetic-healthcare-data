from __future__ import annotations

from common.utilities.ids import IdentityMap, new_internal_id


def test_internal_id_unique_and_prefixed():
    ids = {new_internal_id("PAT") for _ in range(1000)}
    assert len(ids) == 1000
    assert all(i.startswith("PAT_") for i in ids)


def test_identity_map_bidirectional():
    m = IdentityMap()
    m.register("PAT_1", "ehr", "MRN-100")
    m.register("PAT_1", "scheduling", "SCH-42")
    assert m.external("PAT_1", "ehr") == "MRN-100"
    assert m.external("PAT_1", "scheduling") == "SCH-42"
    assert m.internal("ehr", "MRN-100") == "PAT_1"
    assert m.systems("PAT_1") == ["ehr", "scheduling"]
    assert m.external("PAT_1", "claims") is None

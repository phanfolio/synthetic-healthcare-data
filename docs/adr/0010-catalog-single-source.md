# ADR-0010: Catalog is the single source of truth

Status: Accepted (PLAN §4, ADR-010).

## Decision

`common/schemas/dataset.py` is extended with the full field/dataset metadata
model: every field has `dtype`, `required`, `primary_key`, `foreign_key`,
`ts_role`, `domain`, `description` (non-empty, docs-enforced),
`defect_eligible`, `pii_synthetic`; every dataset has `source_system`,
`load_class`, `grain`, `business_purpose`, `update_behavior`,
`known_imperfections`, `downstream_uses`, `unique_keys`, `native_format`,
`status` (implemented/planned), `snapshot_cadence`.

- Catalogs move to `projects/<p>/catalog.py`.
- Validation derives PK, FK, domain and required checks from the catalog; the
  hand-written `ri_checks` lists in both pipelines are deleted.
- Docs (data dictionary, ERD, grain/key tables) are generated from the catalog.

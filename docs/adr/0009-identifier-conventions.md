# ADR-0009: Identifier conventions

Status: Accepted (PLAN §4, ADR-009).

## Decision

- IDs are `<PREFIX>_<zero-padded counter>` with at least 8 digits
  (`PAT_00000123`), from persisted counters. Counters advance deterministically
  because processing order is total (ADR-0002).
- **Exception — slots use content-derived IDs:**
  `SLOT_<provider_id>_<YYYYMMDDTHHMM UTC>`. Slots are published on a rolling
  horizon, so counter order would depend on publication timing.
- Prefixes are unique per project: telehealth prefixes start with `T`
  (`TPAT_`, `TPRV_`, `TAPT_`); hospital prefixes start with `H` (`HPAT_`,
  `HENC_`, `HBED_`). The two projects' IDs never collide in format or meaning.
- Every table has a single-column PK named `<entity>_id`; composite natural
  keys are declared as `unique_keys` in the catalog.

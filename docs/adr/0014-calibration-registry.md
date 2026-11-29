# ADR-0014: Calibration through targets, formulas and registry

Status: Accepted (PLAN §4, ADR-014).

## Decision

- Every behavioral parameter lives in `config/default.yaml`. A sidecar
  `config/assumptions.yaml` entry for each leaf key gives: `units`, `meaning`,
  `tag` (`empirical|derived|simplified|hypothetical|stress`), `provenance`
  (`source_id` from the registry, or `null`), and `rationale`.
- A test walks the config tree and fails if any leaf lacks an assumption entry
  ("no magic numbers" is checkable).
- Calibration targets live in `config/calibration_targets.yaml`, also
  registry-tagged; statistical validation checks them.
- Calibration scripts (`scripts/calibrate_<project>.py`) compute derived
  parameters (e.g. arrival rates from Little's law) and write
  `config/calibrated.yaml`, which overlays default. Each script records its
  formula and inputs in the output file's header.

## Provenance rule

A parameter is tagged `empirical`/`derived` only with a verified source
recorded in the registry (URL, table, retrieval date). Otherwise it is
`hypothetical`/`simplified` with `TODO(calibrate)`.

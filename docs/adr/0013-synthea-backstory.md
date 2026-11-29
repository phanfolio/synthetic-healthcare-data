# ADR-0013: Synthea as optional clinical backstory, with fallback

Status: Accepted (PLAN §4, ADR-0013).

## Decision

**Integration mode** (`clinical.synthea.enabled: true` plus jar present):

1. Pre-generate a Synthea CSV population once per seed into
   `reference_data/synthea/<seed>/` (gitignored).
2. Each time the engine creates a patient, it deterministically matches a
   Synthea person by `(sex, age band, state)`, keyed by `patient_id`.
3. The matched person supplies **prior history only**, before the patient's
   first simulated contact: conditions, medications, observations, allergies —
   exported as an `external_history` set in the EHR system with
   `source = "synthea_import"`.
4. Synthea encounters **after** the first simulated contact are discarded; the
   engine's encounters are authoritative (SPEC §13B "reconcile rather than
   duplicate").

**Fallback** (default in CI): the built-in simplified clinical generators.
Tests use a tiny hand-made Synthea-schema CSV fixture (~5 persons) committed
under `tests/fixtures/synthea/`.

Docker image: build arg `WITH_SYNTHEA=1` downloads a pinned Synthea release jar
and verifies its checksum.

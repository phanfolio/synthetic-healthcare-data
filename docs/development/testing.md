# Testing

How the code is tested. For *what* is checked and why, see
[How the data is checked](../concepts/validation.md).

## Commands

```bash
uv run pytest -q -m "not slow"   # fast suite, about 2 minutes (the everyday check)
uv run pytest -m slow -q         # full-scale checks, sweeps, and 365-day runs
uv run ruff check . && uv run ruff format --check .   # lint and formatting
uv run mypy                      # strict type checks on the engine, contract, and kernel
```

A plain `uv run pytest -q` runs both the fast and the slow tiers.

## Where the tests live

| Folder | What it tests |
|---|---|
| `tests/engine/` | The building blocks and the replay test (same output run one-shot, day by day, and rebuilt) |
| `tests/engine_toy/` | A tiny made-up project used to test the engine without real models |
| `tests/hospital/` | The hospital model, on small configurations |
| `tests/telehealth/` | The telehealth model, on small configurations |
| `projects/dental_outpatient/tests/` | The dental model, on small configurations |
| `tests/fixtures/` | The small configurations those tests use, 14 to 60 simulated days |
| `tests/` (top level) | Shared pieces: IDs, random-number keys, people, money, catalogs, validation |

## Keep the generated docs in sync

The data dictionaries, diagrams, process pages, and assumption lists are built from the table
definitions. A test fails if they are out of date. After changing a definition, rebuild them:

```bash
uv run python -m scripts.shd docs --run projects/hospital_system/run.yaml
```

## Design decisions

Why the code is built the way it is lives in the numbered design records in the sidebar
(for example, [ADR-003 on keyed randomness](../adr/0003-keyed-randomness.md)). The project's history,
including the original specification and the execution log, is in the sidebar under **Project history**.

# Troubleshooting

## Where errors show up

| Where | What you see |
|---|---|
| **Your terminal** | `advance` and the other commands print what failed. The exit code tells you the category (see below) |
| **`status`** | `shd status` shows how far the simulation has run and what deliveries are still pending |
| **`validation/`** | `outputs/<project>/validation/` holds the check results, and `shd validate` prints them |
| **`landing/_control/`** | The control records and `batch_log.ndjson` show which batches were written, and why a batch was partial or a replay |

## Error reference

| Message or symptom | Likely cause and fix |
|---|---|
| `advance` exits with `2` | The run settings, the table definitions, or the engine version changed since the saved state was made. Restore the old settings, or pass `--allow-config-change` if the change is intended. It is recorded in `landing/_control/config_changes.ndjson` |
| `advance` exits with `3` | The clean ground truth failed its checks, which means a bug in the generator. Run `shd validate --full` and read the findings |
| `rebuild` reports a different content hash | A replayed day produced different content, which means something non-deterministic has crept into the model. See [How it works](../concepts/how-it-works.md#randomness-you-can-replay) |
| An unknown scenario kind is rejected | Scenario kinds are checked, not ignored. Compare the `kind:` in your run file with the kinds used in the shipped run files |
| `shd docs --check` reports stale pages | A table definition changed. Run `shd docs` and commit the regenerated pages |
| A batch folder has data files but no control record | The write is still in progress, or it was interrupted. Readers must skip it until the control record appears. If it never does, run `shd status` and check `landing/_control/batch_log.ndjson` |
| Your loaded data has duplicates, blanks, or late rows | That is expected. See [Deliberate flaws](../concepts/defects.md), and check the rows against the flaw ledger |
| `uv run --extra s3 ...` fails to import `s3fs` | Install the extra first: `uv sync --extra s3` |
| `uv run --extra docs mkdocs ...` is not found | Install the extra first: `uv sync --extra docs` |
| The first `advance` seems stuck | It is probably just working through two years of days. Run `shd status` in another terminal to watch the day counter move |

## Still stuck?

Start a small run to take scale out of the picture: the test fixtures in `tests/fixtures/` are
small configurations that simulate 14 to 60 days in seconds. If a small run works and a large one
does not, compare the two run files.

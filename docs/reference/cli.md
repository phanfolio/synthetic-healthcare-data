# CLI

Everything is driven by one command-line tool, `shd`.

```
uv run python -m scripts.shd <command> --run projects/<project>/run.yaml [options]
```

Every command takes `--run`, the path to a project's [run file](configuration.md).

| Command | What it does |
|---|---|
| `init` | Create the starting state and write the day-0 batch |
| `advance --through <date, yesterday, or today>` | Simulate every day that is missing, in order |
| `rebuild --from <date>` | Re-run from an earlier day and confirm the delivered files come out identical |
| `status` | Show how far the simulation has run, the last batch, running counts, and any deferred deliveries |
| `validate [--batch <date> or --full]` | Run the data checks and reconcile every finding with the [flaw ledger](../concepts/defects.md) |
| `truth --as-of <date> --entity <name>` | Show one table as it was on a given day, from the clean ground truth |
| `docs [--check]` | Rebuild the data dictionaries and diagrams from the table definitions. `--check` fails if they are out of date |
| `report` | Write `HANDOFF.md` from measured results |
| `bench` | Run the speed benchmarks |

## Exit codes for `advance`

| Code | Meaning |
|---|---|
| `0` | Success, including when there was nothing to do |
| `2` | The settings changed since the saved state was made. Use `--allow-config-change` to override, and see [Configuration](configuration.md#protection-against-accidental-changes) |
| `3` | The clean ground truth failed its checks |

## Safe to repeat

- `advance --through <a day already delivered>` does nothing and exits `0`.
- `rebuild --from D` restores the saved state from the day before D, re-runs forward, and
  stops with an error if any batch that was already delivered would come out different.

## Where the output goes

See [Quick start → What you get](../getting-started/quick-start.md#what-you-get) for the folder
tour, and [Landing contract](landing-contract.md) for the exact layout of the delivered files.

# Setup

What you need on your machine, and the optional extras.

## Requirements

| Need | Why |
|---|---|
| [uv](https://docs.astral.sh/uv/) | A Python package manager. It installs the right Python (3.11 or newer) and the libraries for you |
| About 1.5 GB of free disk space per project | A full run writes the delivered files, the clean ground truth, and saved checkpoints |
| Time | The first full build of a project takes tens of minutes. See [Benchmarks](../reference/benchmarks.md) |

## Install

```bash
uv sync
```

This creates a `.venv` with the locked library versions. Run every command through
`uv run ...` and you never need to activate it.

## Optional extras

| Extra | Install | Use it for |
|---|---|---|
| Cloud storage | `uv sync --extra s3` | Writing the output to Amazon S3 or another object store instead of a local folder. See [Running it every day](../guides/running-daily.md#storing-output-in-the-cloud) |
| Documentation site | `uv sync --extra docs` | Previewing or publishing this documentation site |

## Run with Docker

If you would rather not install Python, the repo has a `Dockerfile`:

```bash
docker build -t shd .
docker run --rm -v $PWD/outputs:/app/outputs \
  shd advance --run projects/hospital_system/run.yaml --through yesterday
```

The `-v` option keeps the output on your machine, outside the container.

## Preview these docs

```bash
uv run --extra docs mkdocs serve   # opens at http://localhost:8000
```

## Next

Continue with the [Quick start](quick-start.md).

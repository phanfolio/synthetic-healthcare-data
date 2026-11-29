# Benchmarks

How fast the generator runs, and where it misses its speed targets. Timings were measured with
`scripts/bench.py` on a laptop (Apple M1, macOS) and are copied directly from the script's output.

## The short version

| Task | How long | Verdict |
|---|---|---|
| **A new day**, once a project is built | About 2.7 seconds (telehealth), 5.2 seconds (hospital) | Within budget |
| **Checking in on an existing project** (a no-op resume) | About half a second | Within budget |
| **First full build**, hospital, 24 months | About 37 minutes | Slower than the 10-minute goal |
| **First full build**, telehealth, 12 months | About 23 minutes of computing time | Slower than the 5-minute goal |

The everyday workflow, adding one day at a time, is fast. The one-time historical build is slow, but
it only happens once per project, and every replay of it is identical.

## Against the targets

| Target | Goal | Measured | Result |
|---|---|---|---|
| Daily `advance` per project | 10 seconds or less | 0.45 to 0.55 s (no-op), about 2.7 s (telehealth) and 5.2 s (hospital) per real day | Met |
| Size of one saved checkpoint | 200 MB or less | About 35 MB per day's checkpoint | Met |
| Size of the 14 retained daily checkpoints | (same budget) | 397 MB telehealth, 61 MB hospital | Over |
| Telehealth scaling | No more than 2.5 times slower each time the size doubles | 3.25 times, then 3.76 times | Missed |
| Hospital first build (24 months) | 10 minutes or less | 36 min 56 s | Missed |
| Telehealth first build (12 months plus a starting panel) | 5 minutes or less | About 23 minutes | Missed |

The telehealth full-build time was recorded at 56 minutes 24 seconds on a busy machine (42% CPU),
which is about 23 minutes of single-thread computing.

## Scaling

Providers and patients were scaled together over 30 simulated days.

| Providers and patients | Seconds | Slower than the previous row |
|---|---|---|
| 100 and 10,000 | 121 | n/a |
| 200 and 20,000 | 393 | 3.25 times |
| 400 and 40,000 | 1,477 | 3.76 times |

Bigger organizations get slower faster than they get bigger, roughly with the 1.8th power of size.
The cause is that the number of candidate providers examined per request grows with the panel,
and that compounds with the work of scanning each provider's open slots. Capping how many
candidates each request considers would probably get under the target.

For context, the previous generator took 3.46 times longer per doubling and crashed at the largest
size. This engine finishes the largest size, gets daylight-saving transitions right, and is exactly
repeatable.

## Why the first build is slow

Most of the time goes to the plain Python loop that runs about 732 (hospital) or 367 (telehealth)
daily steps, plus building the starting patient panel. This does not affect correctness. Once a
project is built, each new day takes seconds and every replay is byte-identical.

## Run it yourself

```bash
uv run python -m scripts.shd bench
```

The detailed measurements, including the profile of the previous generator that this engine replaced,
are in the [benchmark log](../plans/benchmark-log.md).

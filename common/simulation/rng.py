from __future__ import annotations

import hashlib

import numpy as np


def _entropy(name: str) -> int:
    """Stable, run-independent entropy derived from a stream name.

    Uses SHA-256 rather than Python's built-in ``hash`` (whose seed varies per
    process via PYTHONHASHSEED), so named streams are reproducible across runs.
    """
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big")


class RNGManager:
    """Deterministic, name-keyed random number streams.

    A single master seed fans out into independent streams named by logical
    generator (e.g. ``"patient.demographics"``). Streams are derived from the
    *name*, not creation order, so adding a new generator or increasing a
    population size never reshuffles previously generated records.
    """

    def __init__(self, master_seed: int) -> None:
        self._master = master_seed
        self._streams: dict[str, np.random.Generator] = {}

    @property
    def master_seed(self) -> int:
        return self._master

    def stream(self, name: str) -> np.random.Generator:
        """A long-lived sequential stream (tests and non-engine code only).

        Engine/model code must use :meth:`keyed` (ADR-003); a test greps the
        engine and model packages for ``.stream(`` and fails on any match.
        """
        if name not in self._streams:
            seed_seq = np.random.SeedSequence([self._master, _entropy(name)])
            self._streams[name] = np.random.Generator(np.random.PCG64(seed_seq))
        return self._streams[name]

    def keyed(self, name: str, *key: str | int) -> np.random.Generator:
        """A counter-based stream for one (name, key) combination (ADR-003).

        Built from ``SeedSequence([master, _entropy(name), *_key_entropy(k)])``
        so the draws depend only on the key, never on how much was drawn
        before. Checkpoints therefore carry no RNG state. Constructing a
        ``Generator`` costs ~10-30 us, so callers cache per key within a
        ``run_day`` call only (see ``Ctx.keyed``).
        """
        entropy = [self._master, _entropy(name)]
        entropy.extend(_key_entropy(k) for k in key)
        seed_seq = np.random.SeedSequence(entropy)
        return np.random.Generator(np.random.PCG64(seed_seq))

    def derive_seed(self, name: str) -> int:
        """A deterministic integer seed for non-NumPy RNGs (e.g. Faker).

        Derived from (master, name) so it is stable across runs and distinct
        between logical generators, but independent of the NumPy stream seeds.
        """
        return _entropy(f"{self._master}:{name}")

    def streams(self) -> dict[str, np.random.Generator]:
        return dict(self._streams)

    def state(self) -> dict[str, dict]:
        return {name: gen.bit_generator.state for name, gen in self._streams.items()}

    def restore(self, state: dict[str, dict]) -> None:
        for name, st in state.items():
            gen = np.random.Generator(np.random.PCG64())
            gen.bit_generator.state = st
            self._streams[name] = gen


def _key_entropy(key: str | int) -> int:
    """Stable entropy for one keyed-stream key component."""
    return int.from_bytes(hashlib.sha256(str(key).encode()).digest()[:8], "big")

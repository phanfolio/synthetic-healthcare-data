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
        if name not in self._streams:
            seed_seq = np.random.SeedSequence([self._master, _entropy(name)])
            self._streams[name] = np.random.Generator(np.random.PCG64(seed_seq))
        return self._streams[name]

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

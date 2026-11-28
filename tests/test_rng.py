from __future__ import annotations

from common.simulation.rng import RNGManager


def test_determinism():
    a = RNGManager(42)
    b = RNGManager(42)
    assert (
        a.stream("x").integers(0, 100, 10).tolist() == b.stream("x").integers(0, 100, 10).tolist()
    )


def test_different_seed_different_stream():
    a = RNGManager(1)
    b = RNGManager(2)
    assert (
        a.stream("x").integers(0, 1 << 30, 20).tolist()
        != b.stream("x").integers(0, 1 << 30, 20).tolist()
    )


def test_named_streams_independent():
    mgr = RNGManager(42)
    x = mgr.stream("a")
    y = mgr.stream("b")
    # New stream does not disturb the existing one.
    mgr.stream("c")
    assert mgr.stream("a") is x
    assert mgr.stream("b") is y
    assert x.standard_normal(1000).mean() != y.standard_normal(1000).mean()


def test_stream_by_name_not_creation_order():
    # Drawing from "b" first must yield the same sequence as drawing "b" after "a".
    rng1 = RNGManager(7)
    rng2 = RNGManager(7)
    first = rng1.stream("b").integers(0, 1000, 5).tolist()
    rng2.stream("a")
    second = rng2.stream("b").integers(0, 1000, 5).tolist()
    assert first == second


def test_state_roundtrip():
    mgr = RNGManager(9)
    gen = mgr.stream("s")
    gen.standard_normal(5)
    state = mgr.state()
    restored = RNGManager(9)
    restored.restore(state)
    assert (
        mgr.stream("s").standard_normal(3).tolist()
        == restored.stream("s").standard_normal(3).tolist()
    )

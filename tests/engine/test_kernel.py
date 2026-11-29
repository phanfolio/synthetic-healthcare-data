"""EventCalendar property tests (PLAN M2-1, ADR-002)."""

from __future__ import annotations

import random

from common.simulation.kernel import (
    PRIORITY_ARRIVAL,
    PRIORITY_COMPLETION,
    PRIORITY_PUBLICATION,
    PRIORITY_RELEASE,
    PRIORITY_SNAPSHOT,
    EventCalendar,
)


def _cal_with_random_events(seed: int, n: int = 60) -> EventCalendar:
    rng = random.Random(seed)
    cal = EventCalendar()
    for _ in range(n):
        cal.schedule(
            at_us=rng.randint(0, 1_000),
            priority=rng.choice(
                [
                    PRIORITY_RELEASE,
                    PRIORITY_COMPLETION,
                    PRIORITY_ARRIVAL,
                    PRIORITY_PUBLICATION,
                    PRIORITY_SNAPSHOT,
                ]
            ),
            kind="test.event",
            key=f"k{rng.randint(0, 5)}",
        )
    return cal


def test_pop_order_is_total() -> None:
    """Pops follow (at_us, priority, seq) exactly, whatever insertion order."""
    for seed in range(5):
        cal = _cal_with_random_events(seed)
        popped = list(cal.pop_due(10**9))
        triples = [(e.at_us, e.priority, e.seq) for e in popped]
        assert triples == sorted(triples), f"seed {seed}: pop order not total"
        assert len(set(e.seq for e in popped)) == len(popped)


def test_same_timestamp_priority_classes_ordered() -> None:
    cal = EventCalendar()
    # Insert in reverse priority order; pops must still follow the class table.
    for pri in (PRIORITY_SNAPSHOT, PRIORITY_ARRIVAL, PRIORITY_RELEASE):
        cal.schedule(at_us=100, priority=pri, kind="k", key="")
    order = [e.priority for e in cal.pop_due(101)]
    assert order == [PRIORITY_RELEASE, PRIORITY_ARRIVAL, PRIORITY_SNAPSHOT]


def test_cancel_is_honored() -> None:
    cal = EventCalendar()
    seq = cal.schedule(at_us=50, priority=10, kind="k", key="")
    cal.schedule(at_us=60, priority=10, kind="k", key="")
    cal.cancel(seq)
    popped = list(cal.pop_due(10**9))
    assert all(e.seq != seq for e in popped)
    assert len(popped) == 1


def test_cancel_of_unknown_seq_is_noop() -> None:
    cal = EventCalendar()
    cal.schedule(at_us=50, priority=10, kind="k", key="")
    cal.cancel(999)
    assert len(list(cal.pop_due(10**9))) == 1


def test_round_trip_preserves_order_and_cancellation() -> None:
    cal = _cal_with_random_events(42)
    doomed = [e.seq for e in cal.live_events()[:5]]
    for seq in doomed:
        cal.cancel(seq)
    # Persist first, then consume: the frame is what a checkpoint would carry.
    frame = cal.to_frame()
    before = [(e.at_us, e.priority, e.seq) for e in cal.pop_due(10**9)]
    restored = EventCalendar.from_frame(frame)
    after = [(e.at_us, e.priority, e.seq) for e in restored.pop_due(10**9)]
    assert before == after
    assert all(seq not in {e.seq for e in restored.pop_due(10**9)} for seq in doomed)


def test_round_trip_preserves_pending_count() -> None:
    cal = _cal_with_random_events(7, n=25)
    cal.cancel(next(iter(cal.live_events())).seq)
    expected = cal.pending_count()
    restored = EventCalendar.from_frame(cal.to_frame())
    assert restored.pending_count() == expected


def test_pop_due_stops_at_boundary_exclusive() -> None:
    cal = EventCalendar()
    cal.schedule(at_us=100, priority=10, kind="k", key="")
    cal.schedule(at_us=101, priority=10, kind="k", key="")
    popped = list(cal.pop_due(101))
    assert [e.at_us for e in popped] == [100]
    assert cal.pending_count() == 1


def test_next_seq_never_reused_across_empty_round_trip() -> None:
    cal = EventCalendar()
    seq = cal.schedule(at_us=10, priority=10, kind="k", key="")
    cal.cancel(seq)
    assert list(cal.pop_due(100)) == []  # heap now empty
    # The persisted next_seq must survive the round-trip.
    frame = cal.to_frame()
    restored = EventCalendar.from_frame(frame, next_seq=cal.next_seq())
    assert restored.schedule(at_us=10, priority=10, kind="k", key="") == cal.next_seq()


def test_stale_tombstones_pruned_on_persist() -> None:
    cal = EventCalendar()
    seq = cal.schedule(at_us=10, priority=10, kind="k", key="")
    cal.cancel(seq)
    assert list(cal.pop_due(100)) == []
    assert cal.cancelled_seqs() == set()
    assert cal.to_frame().height == 0


def test_payload_canonicalization() -> None:
    cal = EventCalendar()
    cal.schedule(at_us=1, priority=10, kind="k", key="x", payload={"b": 1, "a": 2})
    event = next(iter(cal.pop_due(10)))
    assert event.payload == '{"a":2,"b":1}'
    assert event.payload_dict() == {"a": 2, "b": 1}


def test_event_at_property_is_utc() -> None:
    cal = EventCalendar()
    cal.schedule(at_us=1_700_000_000_000_000, priority=10, kind="k", key="")
    event = next(iter(cal.pop_due(10**18)))
    assert str(event.at.tzinfo) == "UTC" or event.at.utcoffset().total_seconds() == 0

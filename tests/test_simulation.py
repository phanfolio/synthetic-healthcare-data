from __future__ import annotations

from datetime import UTC, datetime

import pytest

from common.simulation.event_log import Event, EventLog
from common.simulation.state import StateStore
from common.simulation.state_machine import StateMachine, StateMachineError


def _ts(iso: str) -> datetime:
    return datetime.fromisoformat(iso).replace(tzinfo=UTC)


def test_event_log_append_and_frame():
    log = EventLog()
    log.append(
        Event(
            event_id="E1",
            event_type="appointment_booked",
            entity_type="appointment",
            entity_id="APP_1",
            occurred_at=_ts("2024-01-01T10:00:00+00:00"),
            recorded_at=_ts("2024-01-01T10:00:02+00:00"),
            source_system="scheduling",
        )
    )
    assert len(log) == 1
    frame = log.to_frame()
    assert frame.height == 1
    assert frame["source_system"][0] == "scheduling"
    assert frame["payload"][0] == "{}"


def test_event_log_empty_frame_has_schema():
    frame = EventLog().to_frame()
    assert frame.height == 0
    assert set(frame.columns) == {
        "event_id",
        "event_type",
        "entity_type",
        "entity_id",
        "occurred_at",
        "recorded_at",
        "source_system",
        "payload",
    }


def test_state_store_roundtrip():
    store = StateStore()
    store.put("patient", "P1", {"age": 42})
    assert store.get("patient", "P1") == {"age": 42}
    snap = store.snapshot()
    store2 = StateStore()
    store2.restore(snap)
    assert store2.get("patient", "P1") == {"age": 42}
    assert store2.entity_types() == ["patient"]


def test_state_machine_valid_transition():
    sm = StateMachine(
        name="appointment",
        states={"requested", "scheduled", "completed", "cancelled"},
        transitions={
            "requested": {"scheduled", "cancelled"},
            "scheduled": {"completed", "cancelled"},
        },
        initial="requested",
    )
    assert sm.state == "requested"
    assert sm.can("scheduled")
    sm.transition("scheduled")
    sm.transition("completed")
    assert sm.state == "completed"


def test_state_machine_invalid_transition():
    sm = StateMachine(
        name="appointment",
        states={"requested", "completed"},
        transitions={"requested": {"completed"}},
        initial="requested",
    )
    # Can't jump straight from requested to requested-completed twice.
    sm.transition("completed")
    with pytest.raises(StateMachineError):
        sm.transition("completed")

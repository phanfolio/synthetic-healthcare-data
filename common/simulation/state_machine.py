from __future__ import annotations


class StateMachineError(Exception):
    """Raised on an invalid business-process transition."""


class StateMachine:
    """Validates transitions between named business states.

    Enforces that events move an entity through only valid lifecycle transitions
    (e.g. an appointment cannot go directly from ``requested`` to ``completed``).
    """

    def __init__(
        self,
        name: str,
        states: set[str],
        transitions: dict[str, set[str]],
        initial: str,
    ) -> None:
        if initial not in states:
            raise ValueError(f"initial state {initial!r} not in states")
        unknown = set(transitions) - states
        if unknown:
            raise ValueError(f"transitions reference unknown states: {sorted(unknown)}")
        self.name = name
        self.states = states
        self.transitions = transitions
        self.current = initial

    @property
    def state(self) -> str:
        return self.current

    def can(self, new_state: str) -> bool:
        return new_state in self.transitions.get(self.current, set())

    def transition(self, new_state: str) -> str:
        if new_state not in self.states:
            raise StateMachineError(f"{self.name}: unknown state {new_state!r}")
        if not self.can(new_state):
            raise StateMachineError(
                f"{self.name}: invalid transition {self.current!r} -> {new_state!r}"
            )
        self.current = new_state
        return self.current


class LifecycleMachine:
    """ADR-008: a status lifecycle *definition* validated per entity.

    Unlike :class:`StateMachine` (which tracks one instance's current state),
    a ``LifecycleMachine`` is the transition table for a whole entity class.
    The engine tracks each entity's current state in the persisted
    ``lifecycle`` state table and validates every move through
    ``Ctx.transition``, so an illegal transition raises in ground truth.
    """

    def __init__(
        self,
        name: str,
        states: set[str],
        transitions: dict[str, set[str]],
        initial: str,
    ) -> None:
        if initial not in states:
            raise ValueError(f"initial state {initial!r} not in states")
        unknown = set(transitions) - states
        if unknown:
            raise ValueError(f"transitions reference unknown states: {sorted(unknown)}")
        for targets in transitions.values():
            bad = targets - states
            if bad:
                raise ValueError(f"transitions target unknown states: {sorted(bad)}")
        self.name = name
        self.states = states
        self.transitions = transitions
        self.initial = initial

    def allowed(self, current: str, new_state: str) -> bool:
        if new_state not in self.states:
            raise StateMachineError(f"{self.name}: unknown state {new_state!r}")
        return new_state in self.transitions.get(current, set())

    def mermaid(self) -> str:
        """Render the machine as Mermaid ``stateDiagram-v2`` lines (docs)."""
        lines = ["stateDiagram-v2", f"    [*] --> {self.initial}"]
        for source in sorted(self.transitions):
            for target in sorted(self.transitions[source]):
                lines.append(f"    {source} --> {target}")
        return "\n".join(lines)

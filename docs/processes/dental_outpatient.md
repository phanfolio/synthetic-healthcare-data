# Business processes — dental outpatient

Each diagram shows the stages one kind of record moves through, such as a location going from planned to open. An arrow is an allowed move. If the simulation ever tries a move that is not drawn here, the run stops with an error instead of producing impossible data.

## `appointment` lifecycle

```mermaid
stateDiagram-v2
    [*] --> SCH
    ARR --> CMP
    CNF --> ARR
    CNF --> BRK
    CNF --> CXO
    CNF --> CXP
    CNF --> RSC
    SCH --> ARR
    SCH --> BRK
    SCH --> CNF
    SCH --> CXO
    SCH --> CXP
    SCH --> RSC
```

## `claim` lifecycle

```mermaid
stateDiagram-v2
    [*] --> submitted
    adjudicated --> closed
    adjudicated --> paid
    denied --> closed
    paid --> closed
    submitted --> adjudicated
    submitted --> denied
```

## `facility` lifecycle

```mermaid
stateDiagram-v2
    [*] --> planned
    open --> closed
    planned --> closed
    planned --> open
```

## `provider` lifecycle

```mermaid
stateDiagram-v2
    [*] --> hired
    active --> terminated
    hired --> active
    hired --> terminated
```

## `recall` lifecycle

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> lapsed
    pending --> scheduled
    scheduled --> completed
    scheduled --> pending
```

## `treatment_plan` lifecycle

```mermaid
stateDiagram-v2
    [*] --> open
    open --> closed
    open --> completed
```

## `treatment_plan_item` lifecycle

```mermaid
stateDiagram-v2
    [*] --> presented
    accepted --> scheduled
    presented --> accepted
    presented --> declined
    scheduled --> accepted
    scheduled --> completed
```

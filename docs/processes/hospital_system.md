# Business processes — hospital system

State machines from `projects/hospital_system/model/lifecycles.py` (ADR-008); handlers change status only through `ctx.transition`, and illegal transitions raise in ground truth.

## `bed` lifecycle

```mermaid
stateDiagram-v2
    [*] --> available
    available --> blocked_maintenance
    available --> dirty
    available --> occupied
    available --> surge_open
    available --> unstaffed
    blocked_maintenance --> available
    cleaning --> available
    dirty --> cleaning
    occupied --> blocked_maintenance
    occupied --> dirty
    surge_open --> available
    surge_open --> occupied
    unstaffed --> available
```

## `bed_request` lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> assigned
    queued --> cancelled
```

## `discharge_plan` lifecycle

```mermaid
stateDiagram-v2
    [*] --> open
    barriers_open --> ordered
    open --> barriers_open
    open --> ordered
    ordered --> discharged
```

## `encounter` lifecycle

```mermaid
stateDiagram-v2
    [*] --> registered
    admitted --> left_ama
    admitted --> medically_ready
    boarding --> admitted
    discharge_ordered --> discharged
    elective_scheduled --> admitted
    elective_scheduled --> cancelled
    in_ed --> admitted
    in_ed --> boarding
    in_ed --> discharged
    in_ed --> left_ama
    medically_ready --> discharge_ordered
    medically_ready --> left_ama
    registered --> elective_scheduled
    registered --> lwbs
    registered --> triaged
    triaged --> in_ed
    triaged --> lwbs
```

## `planned_shift` lifecycle

```mermaid
stateDiagram-v2
    [*] --> published
    published --> cancelled
```

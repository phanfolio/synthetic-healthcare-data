# Business processes — behavioral telehealth

State machines from `projects/behavioral_telehealth/model/lifecycles.py` (ADR-008); handlers change status only through `ctx.transition`, and illegal transitions raise in ground truth.

## `appointment` lifecycle

```mermaid
stateDiagram-v2
    [*] --> scheduled
    confirmed --> cancelled_patient
    confirmed --> cancelled_provider
    confirmed --> completed
    confirmed --> late_cancel
    confirmed --> no_show
    confirmed --> rescheduled
    rescheduled --> cancelled_patient
    rescheduled --> completed
    rescheduled --> confirmed
    rescheduled --> no_show
    scheduled --> cancelled_patient
    scheduled --> cancelled_provider
    scheduled --> completed
    scheduled --> confirmed
    scheduled --> no_show
    scheduled --> rescheduled
```

## `claim` lifecycle

```mermaid
stateDiagram-v2
    [*] --> draft
    adjudicated --> denied
    adjudicated --> paid
    adjudicated --> partially_paid
    appealed --> closed
    appealed --> denied
    appealed --> paid
    clearinghouse_accepted --> adjudicated
    clearinghouse_accepted --> denied
    clearinghouse_rejected --> closed
    clearinghouse_rejected --> corrected
    corrected --> resubmitted
    denied --> appealed
    denied --> closed
    denied --> corrected
    denied --> written_off
    draft --> submitted
    paid --> closed
    partially_paid --> closed
    resubmitted --> adjudicated
    resubmitted --> denied
    resubmitted --> paid
    submitted --> adjudicated
    submitted --> clearinghouse_accepted
    submitted --> clearinghouse_rejected
    submitted --> denied
```

## `intake` lifecycle

```mermaid
stateDiagram-v2
    [*] --> in_progress
    in_progress --> abandoned
    in_progress --> completed
```

## `scheduling_request` lifecycle

```mermaid
stateDiagram-v2
    [*] --> open
    offered --> booked
    offered --> open
    offered --> waitlisted
    open --> closed
    open --> offered
    open --> waitlisted
    waitlisted --> booked
    waitlisted --> closed
    waitlisted --> open
```

## `waitlist_entry` lifecycle

```mermaid
stateDiagram-v2
    [*] --> waiting
    waiting --> abandoned
    waiting --> booked
    waiting --> ineligible
    waiting --> timeout
```

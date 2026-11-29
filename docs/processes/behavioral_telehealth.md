# Business processes — behavioral telehealth

Each diagram shows the stages one kind of record moves through, such as a bed going from available to occupied to dirty to cleaning. An arrow is an allowed move. If the simulation ever tries a move that is not drawn here, the run stops with an error instead of producing impossible data.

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

from __future__ import annotations

from enum import StrEnum


class TimestampSemantic(StrEnum):
    """Standard meanings for timestamp fields across source systems.

    Keeping these distinct (rather than one generic ``timestamp``) is what allows
    downstream point-in-time reconstruction and temporal-leakage prevention.
    """

    scheduled = "scheduled"  # when the event was planned to occur
    occurred = "occurred"  # when it actually happened
    recorded = "recorded"  # when the source system wrote it down
    effective_start = "effective_start"  # start of an effective-dated range
    effective_end = "effective_end"  # end of an effective-dated range
    extracted = "extracted"  # when the record was exported from the source

"""Exact integer-cent helpers for money columns.

Money is emitted as Float64 dollars (legacy, kept for backward compatibility)
and as a sibling Int64 ``<column>_cents`` column. Cents are exact; float sums
drift, so sum and reconcile on the ``_cents`` columns.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import polars as pl


def to_cents(amount: float | None) -> int | None:
    """Dollars to integer cents, rounding half-up on the float's shortest repr.

    ``2.675`` -> ``268`` (the float's repr is ``2.675``, not its binary value).
    """
    if amount is None:
        return None
    return int(Decimal(repr(float(amount))).scaleb(2).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def cents_expr(col: str) -> pl.Expr:
    """Vectorised :func:`to_cents` for a Float64 dollars column (nulls stay null).

    Goes through the float's shortest string repr and an exact Decimal so the
    result matches :func:`to_cents` (polars' default rounding is half-to-even,
    so the mode is set explicitly).
    """
    return (
        pl.col(col)
        .cast(pl.String)
        .cast(pl.Decimal(38, 10))
        .mul(100)
        .round(0, mode="half_away_from_zero")
        .cast(pl.Int64)
    )

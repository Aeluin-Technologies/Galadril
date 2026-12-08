"""Typed, offline oracles for the attributed empirical E2E fixtures."""

from __future__ import annotations

import csv
import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

_FIXTURES = Path(__file__).parent / "fixtures"
RETAIL_LOAD_STOCK = "85123A"
_RETAIL_DESCRIPTION = "WHITE HANGING HEART T-LIGHT HOLDER"
RETAIL_LOAD_SHA256 = (
    "2bd2f5cb9cbdb44240d9c8f5a454ed5a6d9661d6a36a546364c2ecaaf6c242bc"
)
RETAIL_SOURCE_SHA256 = (
    "f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b"
)
RETAIL_LOAD_REQUESTS = 144


@dataclass(frozen=True, slots=True)
class RetailRow:
    """One source-preserving transaction line with anonymized customer ID."""

    source_row: int
    customer_id: int
    invoice_no: str
    stock_code: str
    description: str
    quantity: int
    invoice_date: str
    unit_price: float
    country: str

    @property
    def cancelled(self) -> bool:
        """Uses the source dataset's documented cancellation convention."""
        return self.invoice_no.startswith("C")


@dataclass(frozen=True, slots=True)
class TrialRow:
    """One included randomized assignment and primary shopping outcome."""

    record_id: int
    condition: int
    units_selected: float


@dataclass(frozen=True, slots=True)
class TrialEstimate:
    """Independent unadjusted treatment-control contrast and normal interval."""

    difference: float
    standard_error: float
    lower: float
    upper: float


def load_retail_rows(path: Path | None = None) -> tuple[RetailRow, ...]:
    """Loads the pinned retail extract without contacting the source host."""
    with (path if path is not None else _FIXTURES / "retail.csv").open(
        encoding="utf-8", newline=""
    ) as source:
        reader = csv.DictReader(source)
        return tuple(
            RetailRow(
                source_row=int(row["source_row"]),
                customer_id=int(row["customer_id"]),
                invoice_no=row["invoice_no"],
                stock_code=row["stock_code"],
                description=row["description"],
                quantity=int(row["quantity"]),
                invoice_date=row["invoice_date"],
                unit_price=float(row["unit_price"]),
                country=row["country"],
            )
            for row in reader
        )


def load_retail_load_cohort() -> tuple[RetailRow, ...]:
    """Read the exact immutable SKU cohort before opening the test environment."""
    path = _FIXTURES / "retail_local_load.csv"
    if hashlib.sha256(path.read_bytes()).hexdigest() != RETAIL_LOAD_SHA256:
        raise ValueError("Unexpected retail load cohort digest")
    rows = load_retail_rows(path)
    source_rows = [row.source_row for row in rows]
    if (
        len(rows) != RETAIL_LOAD_REQUESTS
        or len({row.invoice_no for row in rows}) != len(rows)
        or sorted(set(source_rows)) != source_rows
        or any(
            row.stock_code != RETAIL_LOAD_STOCK
            or row.description != _RETAIL_DESCRIPTION
            or not row.invoice_no.isdecimal()
            or row.quantity <= 0
            or row.unit_price <= 0.0
            for row in rows
        )
    ):
        raise ValueError("Expected distinct positive sale invoices for one SKU")
    return rows


def load_trial_rows() -> tuple[TrialRow, ...]:
    """Loads only assignment and outcome, excluding source participant IDs."""
    with (_FIXTURES / "trial.csv").open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        return tuple(
            TrialRow(
                record_id=int(row["record_id"]),
                condition=int(row["condition"]),
                units_selected=float(row["units_selected"]),
            )
            for row in reader
        )


def trial_estimate(rows: tuple[TrialRow, ...]) -> TrialEstimate:
    """Computes a prespecified unadjusted contrast for randomized arms 1 and 6."""
    treated = [row.units_selected for row in rows if row.condition == 1]
    control = [row.units_selected for row in rows if row.condition == 6]
    if len(treated) < 2 or len(control) < 2:
        raise ValueError("Both randomized arms require at least two outcomes")
    treated_mean = math.fsum(treated) / len(treated)
    control_mean = math.fsum(control) / len(control)
    treated_var = math.fsum(
        (value - treated_mean) ** 2 for value in treated
    ) / (len(treated) - 1)
    control_var = math.fsum(
        (value - control_mean) ** 2 for value in control
    ) / (len(control) - 1)
    standard_error = math.sqrt(
        treated_var / len(treated) + control_var / len(control)
    )
    difference = treated_mean - control_mean
    return TrialEstimate(
        difference=difference,
        standard_error=standard_error,
        lower=difference - 1.96 * standard_error,
        upper=difference + 1.96 * standard_error,
    )

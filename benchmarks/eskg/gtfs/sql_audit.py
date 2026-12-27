"""Classify import differences without changing the source values or RDF."""

from collections import Counter
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from eskg.gtfs.seed import Record, Value, required

_KEYS: dict[str, tuple[str, ...]] = {
    "SHAPES": ("shape_id", "shape_pt_sequence"),
    "STOPS": ("stop_id",),
    "STOP_TIMES": ("trip_id", "stop_id", "arrival_time"),
}
_COLUMNS: dict[str, tuple[str, ...]] = {
    "SHAPES": ("shape_pt_lat", "shape_pt_lon", "shape_dist_traveled"),
    "STOPS": ("stop_lat", "stop_lon"),
    "STOP_TIMES": ("shape_dist_traveled",),
}
_LIMIT = Decimal("999.999999999999999")
_STEP = Decimal("0.000000000000001")


def classify(csv_value: Value, sql_value: Value) -> str:
    """Distinguish exact decimal equality from DECIMAL(18,15) quantization."""
    if csv_value is None or sql_value is None:
        return "null_change"
    try:
        source, actual = Decimal(csv_value), Decimal(sql_value)
        if not source.is_finite() or not actual.is_finite():
            return "invalid_numeric"
        if source == actual:
            return "lexical_only"
        if abs(source) > _LIMIT and actual == _LIMIT.copy_sign(source):
            return "saturated"
        if source.quantize(_STEP, rounding=ROUND_HALF_UP) == actual:
            return "rounded"
        return "other_numeric"
    except InvalidOperation:
        return "invalid_numeric"


def audit_table(
    table: str, csv_rows: list[Record], sql_rows: list[Record]
) -> dict[str, Counter[str]]:
    """Compare every field by exact composite key or full row multiset."""
    if table not in _KEYS:
        if Counter(tuple(sorted(row.items())) for row in csv_rows) != Counter(
            tuple(sorted(row.items())) for row in sql_rows
        ):
            raise ValueError(f"{table} changed outside decimal fields")
        return {}
    fields = _KEYS[table]
    pending = {
        tuple(required(row, field) for field in fields): row for row in csv_rows
    }
    if len(pending) != len(csv_rows):
        raise ValueError(f"Duplicate CSV key in {table}")
    result: dict[str, Counter[str]] = {}
    for actual in sql_rows:
        key = tuple(required(actual, field) for field in fields)
        original = pending.pop(key, None)
        if original is None or actual.keys() != original.keys():
            raise ValueError(
                f"Duplicate, unknown or malformed SQL row in {table}"
            )
        for column, old in original.items():
            new = actual[column]
            if new == old:
                continue
            if column not in _COLUMNS[table]:
                raise ValueError(f"Nondecimal SQL mismatch in {table}.{column}")
            counts = result.setdefault(column, Counter())
            counts[classify(old, new)] += 1
            if old is not None and new is not None:
                try:
                    if float(old) != float(new):
                        counts["binary64_changed"] += 1
                except ValueError:
                    counts["binary64_unavailable"] += 1
    if pending:
        raise ValueError(f"Missing SQL keys in {table}")
    return result

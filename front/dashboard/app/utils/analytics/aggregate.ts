import type { AnalyticsRow, Measure, Scalar } from "./contract.ts";
import {
  type Amount,
  countAmount,
  decimal,
  divide,
  order,
  plus,
} from "./decimal.ts";
import { members } from "./snapshot.ts";
import { ensure } from "./validation.ts";

/** Parse each participating numeric observation once per measure, independent of pivot depth. */
export const aggregate = (measure: Measure) => {
  const cache = new Map<string, Amount>();
  const number = (value: string) => {
    const known = cache.get(value);
    if (known) return known;
    const n = decimal(value);
    cache.set(value, n);
    return n;
  };
  return (rows: readonly AnalyticsRow[]): Amount | null => {
    const { field, op } = measure;
    if (op === "count") return countAmount(rows.length);
    if (op === "distinct") {
      const values = new Set<Scalar>();
      for (const row of rows)
        for (const value of members(row.values[field] ?? null))
          if (value !== null) values.add(value);
      return countAmount(values.size);
    }
    let total = countAmount(0),
      denominator = countAmount(0),
      count = 0;
    let extreme: Amount | null = null;
    const sample: Amount[] = [];
    for (const row of rows) {
      const raw = row.values[field];
      if (raw === null) continue;
      ensure(typeof raw === "string");
      const value = number(raw);
      if (op === "ratio") {
        ensure(measure.denominator);
        const base = row.values[measure.denominator];
        if (base === null) continue;
        ensure(typeof base === "string");
        denominator = plus(denominator, number(base));
      }
      count++;
      if (op === "median") sample.push(value);
      else if (op === "min" || op === "max") {
        if (!extreme || order(value, extreme) === (op === "min" ? -1 : 1))
          extreme = value;
      } else total = plus(total, value);
    }
    if (!count) return null;
    if (op === "min" || op === "max") return extreme;
    if (op === "mean") return divide(total, countAmount(count));
    if (op === "ratio")
      return denominator.numerator === 0n ? null : divide(total, denominator);
    if (op === "median") {
      sample.sort(order);
      const midpoint = Math.floor(count / 2);
      const right = sample[midpoint],
        left = sample[midpoint - 1];
      ensure(right);
      if (count % 2) return right;
      ensure(left);
      return divide(plus(left, right), countAmount(2));
    }
    return total;
  };
};

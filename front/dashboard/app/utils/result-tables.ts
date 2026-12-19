import { record, records } from "../../shared/records.ts";

/** Named scalar results on an admitted partition report. */
export type ResultRow = Readonly<Record<string, string | number | boolean>>;
export type ResultTables = Readonly<Record<string, readonly ResultRow[]>>;

const identifier = (key: string) =>
  /^[a-zA-Z_]\w{0,127}$/.test(key) &&
  !["__proto__", "prototype", "constructor"].includes(key);
const parseRow = (raw: Record<string, unknown>): ResultRow => {
  const entries = Object.entries(raw);
  if (!entries.length || entries.length > 32)
    throw new Error("INVALID_COLUMNS");
  return Object.fromEntries(
    entries.map(([key, value]) => {
      if (
        identifier(key) &&
        (typeof value === "boolean" ||
          (typeof value === "string" &&
            value.length > 0 &&
            Array.from(value).length <= 256) ||
          (typeof value === "number" &&
            Number.isFinite(value) &&
            (!Number.isInteger(value) || Number.isSafeInteger(value))))
      )
        return [key, value];
      throw new Error("INVALID_CELL");
    }),
  );
};

/** Require a consistent scalar schema within each complete table. */
export const resultTables = (raw: unknown): ResultTables => {
  if (raw === undefined) return {};
  const entries = Object.entries(record(raw));
  if (!entries.length || entries.length > 16) throw new Error("INVALID_TABLES");
  return Object.fromEntries(
    entries.map(([key, value]) => {
      if (
        !identifier(key) ||
        !Array.isArray(value) ||
        !value.length ||
        value.length > 512
      )
        throw new Error("INVALID_TABLE");
      const rows = records(value).map(parseRow);
      const first = rows[0];
      if (!first) throw new Error("EMPTY_TABLE");
      const columns = Object.keys(first);
      for (const row of rows)
        if (
          Object.keys(row).length !== columns.length ||
          columns.some((column) => typeof row[column] !== typeof first[column])
        )
          throw new Error("INCONSISTENT_TABLE");
      return [key, rows];
    }),
  );
};

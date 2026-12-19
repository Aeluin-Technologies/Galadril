/** Shared wire primitives. Errors contain neither selectors nor data. */
export function ensure(condition: unknown): asserts condition {
  if (!condition) throw new TypeError("ANALYTICS_INVALID");
}

/** Decode the JSON scalar returned by GraphQL. */
export const decoded = (value: unknown): unknown => {
  if (typeof value !== "string") return value;
  ensure(value.length <= 16777216);
  try {
    const result: unknown = JSON.parse(value);
    return result;
  } catch {
    throw new TypeError("ANALYTICS_JSON");
  }
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" &&
  value !== null &&
  !Array.isArray(value) &&
  (Object.getPrototypeOf(value) === Object.prototype ||
    Object.getPrototypeOf(value) === null);
/** Only plain object members declared by the wire contract may pass. */
export const object = (value: unknown, keys?: readonly string[]) => {
  ensure(
    isRecord(value) &&
      (!keys || Object.keys(value).every((key) => keys.includes(key))),
  );
  return value;
};
/** Validate an array before decoding any of its members. */
export const list = (value: unknown, max: number, min = 0): unknown[] => {
  ensure(Array.isArray(value) && value.length >= min && value.length <= max);
  return value;
};
/** Reject duplicate identifiers and ordinals. */
export const unique = <T>(values: T[]) => {
  ensure(new Set(values).size === values.length);
  return values;
};
/** Decode a closed wire enum without assertions. */
export const choice = <const T extends string>(
  value: unknown,
  choices: readonly T[],
): T => {
  const selected = choices.find((item) => item === value);
  ensure(selected !== undefined);
  return selected;
};
/** Decode bounded, nonempty human-readable labels. */
export const label = (value: unknown, max = 120) => {
  ensure(
    typeof value === "string" &&
      value.trim() &&
      value.length <= max * 2 &&
      Array.from(value).length <= max &&
      !/\p{Cc}/u.test(value),
  );
  return value;
};
const encoder = new TextEncoder();
/** Bound selector bytes as well as character count. */
export const selector = (value: unknown) => {
  const result = label(value, 512);
  ensure(encoder.encode(result).length <= 512);
  return result;
};
/** Stable schema name, safe to use as an own dictionary key. */
export const name = (value: unknown) => {
  ensure(
    typeof value === "string" &&
      /^[A-Za-z_][A-Za-z_0-9]{0,62}$/.test(value) &&
      !["__proto__", "prototype", "constructor"].includes(value),
  );
  return value;
};
/** Decode a bounded integer without truncation. */
export const integer = (value: unknown, min: number, max: number) => {
  ensure(
    typeof value === "number" &&
      Number.isSafeInteger(value) &&
      value >= min &&
      value <= max,
  );
  return value;
};
/** Strict JSON boolean. */
export const bool = (value: unknown) => {
  ensure(typeof value === "boolean");
  return value;
};
/** Resolve a required reference. */
export const byId = <T extends { id: string }>(
  values: readonly T[],
  id: string,
) => {
  const result = values.find((value) => value.id === id);
  ensure(result);
  return result;
};

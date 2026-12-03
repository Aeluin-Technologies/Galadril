/** Unknown external payloads stay untrusted until individual fields are validated. */
const isRecord = (value: unknown): value is Record<string, unknown> => {
  return value !== null && typeof value === "object" && !Array.isArray(value);
};

/** Callers validate required fields; malformed optional envelopes expose no properties. */
export const record = (value: unknown): Record<string, unknown> => {
  return isRecord(value) ? value : {};
};

/** Normalize collection envelopes without assigning unchecked field types to their entries. */
export const records = (value: unknown): Record<string, unknown>[] => {
  return Array.isArray(value) ? value.map((item: unknown) => record(item)) : [];
};

/** Required protocol strings must fail closed instead of becoming "undefined" on the wire. */
export const text = (value: unknown): string => {
  if (typeof value !== "string") throw new Error("Invalid protocol string");
  return value;
};

/** Private protocol strings remain untrusted after JSON decoding. */
export const parseObject = (value: unknown): Record<string, unknown> => {
  const payload: unknown = JSON.parse(text(value));
  return record(payload);
};

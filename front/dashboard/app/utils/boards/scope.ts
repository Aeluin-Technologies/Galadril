import { record, records } from "../../../shared/records.ts";
import type { Definition, Snapshot } from "../analytics/contract.ts";

export type ScopeRequest = {
  source: string;
  indices: number[];
  fields?: string[];
};
const canonical = (value: unknown): string =>
  JSON.stringify(value, (_key: string, input: unknown) =>
    input && typeof input === "object" && !Array.isArray(input)
      ? Object.fromEntries(
          Object.entries(record(input)).sort(([a], [b]) => a.localeCompare(b)),
        )
      : input,
  );

/** Require the Gateway response to match the confirmed scope before staging a control manifest. */
export const pinnedInputs = (
  definition: Definition,
  snapshot: Snapshot,
  selection: ScopeRequest[],
  raw: unknown,
) => {
  const inputs = records(record(raw).inputs);
  if (
    !selection.length ||
    selection.length > 8 ||
    inputs.length !== selection.length
  )
    throw new Error("INVALID_SCOPE");
  return selection.map(({ source, indices, fields }, index) => {
    const input = definition.sources.find((item) => item.id === source)?.input;
    const projection = snapshot.sources[source];
    if (
      !input ||
      !projection ||
      input.kind === "causal" ||
      !indices.length ||
      indices.some((i) => projection.rows[i]?.index !== i)
    )
      throw new Error("INVALID_SCOPE");
    const expected = {
      kind: "analytical",
      input,
      snapshot: projection.snapshot,
      indices,
      fields: fields ?? input.fields.map((item) => item.split("=")[0]),
    };
    if (canonical(inputs[index]) !== canonical(expected))
      throw new Error("INVALID_SCOPE");
    return expected;
  });
};

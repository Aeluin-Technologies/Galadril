import type { Definition, Snapshot } from "../analytics/contract.ts";
import { parseDefinition } from "../analytics/definition.ts";
import { ensure } from "../analytics/validation.ts";

const columns = {
  graph: "text",
  kind: "text",
  source: "text",
  target: "text",
  status: "text",
  method: "text",
  detail: "text",
  run: "text",
  scale: "integer",
  lag: "integer",
  samples: "integer",
  value: "decimal",
  lower: "decimal",
  upper: "decimal",
  probability: "decimal",
};

/** Counts records only. Effect sizes have no additive meaning across estimands. */
export const studyBoard = (
  entity: string,
  run: string,
  caption: (key: string) => string,
) => {
  const fields = Object.entries(columns).map(([id, kind]) => ({
    id,
    source: "study",
    label: caption(id),
    semantic: "study_" + id,
    kind,
  }));
  return parseDefinition({
    version: 1,
    title: caption("title"),
    group: "study",
    sources: [
      {
        id: "study",
        label: caption("title"),
        grain: "study_record",
        input: {
          kind: "causal",
          ids: [entity],
          ...(run ? { run } : {}),
          fields: fields.map((f) => f.id + "=@study." + f.id),
        },
      },
    ],
    fields,
    measures: [
      {
        id: "records",
        label: caption("records"),
        source: "study",
        op: "count",
        field: "status",
      },
    ],
    widgets: [
      {
        id: "evidence",
        title: caption("distribution"),
        kind: "pivot",
        rows: ["graph", "kind"],
        columns: ["status"],
        measures: ["records"],
        width: 12,
      },
    ],
  });
};

/** Never render a reconfigured alias as a scientific fact. */
export const isStudy = (view: Definition) =>
  view.sources.some(
    ({ id, input }) =>
      id === "study" &&
      input.kind === "causal" &&
      input.ids.length === 1 &&
      Object.entries(columns).every(
        ([key, kind]) =>
          input.fields.includes(key + "=@study." + key) &&
          view.fields.some(
            (f) => f.id === key && f.source === id && f.kind === kind,
          ),
      ),
  );

/** Preserve sample order, zero and explicit absence under linked filters. */
export const studyRows = (snapshot: Snapshot, indices: readonly number[]) =>
  indices.map((index) => {
    const row = snapshot.sources.study?.rows[index];
    ensure(row);
    const field = (key: string) => {
      const value = row.values[key];
      ensure(typeof value === "string");
      return value;
    };
    const estimate = (key: string) =>
      row.values[key] === null ? null : field(key);
    return {
      index,
      graph: field("graph"),
      kind: field("kind"),
      source: field("source"),
      target: field("target"),
      status: field("status"),
      method: field("method"),
      detail: field("detail"),
      run: field("run"),
      scale: field("scale"),
      lag: field("lag"),
      samples: field("samples"),
      value: estimate("value"),
      lower: estimate("lower"),
      upper: estimate("upper"),
      probability: estimate("probability"),
    };
  });

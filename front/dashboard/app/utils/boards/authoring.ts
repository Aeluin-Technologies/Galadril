import type {
  Source,
  Definition,
  DashboardTemplate,
  Widget,
  StoredSource,
} from "../analytics/contract.ts";

/** Fresh identifiers carry no semantic link until an author supplies one. */
export const identifier = (kind: string) =>
  kind + "_" + crypto.randomUUID().replaceAll("-", "").slice(0, 12);
export const selectorInput = (
  kind: StoredSource["kind"],
  fields: string[],
): StoredSource => {
  if (kind === "pipeline")
    return { kind, fields, pipeline: "", step: "", run: "" };
  if (kind === "instances")
    return {
      kind,
      fields,
      ids: [],
      installation: {
        capability_id: "",
        version: "",
        revision: "",
        workspace_id: "",
      },
    };
  if (kind === "causal") return { kind, fields, ids: [] };
  return {
    kind,
    fields,
    ids: [],
    start_ms: Date.now() - 86400000,
    end_ms: Date.now(),
  };
};
/** Installed templates describe what to show, never where to obtain the observations. */
export const instantiate = (template: DashboardTemplate): Definition => {
  const copy = structuredClone(template);
  return {
    ...copy,
    sources: copy.sources.map((source) => ({
      ...source,
      input: selectorInput(source.input.kind, source.input.fields),
    })),
  };
};
export const newSource = (label: string): Source => ({
  id: identifier("data"),
  label,
  grain: "observation",
  input: selectorInput("events", [""]),
});
export const newWidget = (definition: Definition, title: string): Widget => ({
  id: identifier("view"),
  title,
  kind: "pivot",
  rows: definition.fields.slice(0, 1).map((item) => item.id),
  columns: [],
  measures: definition.measures.slice(0, 1).map((item) => item.id),
  width: 6,
});
export const blankBoard = (
  title: string,
  label: string,
  count: string,
): Definition => {
  const source = newSource(label);
  const draft: Definition = {
    version: 1,
    title,
    sources: [source],
    fields: [{ id: "dimension", source: source.id, label: "", kind: "text" }],
    measures: [
      {
        id: "n",
        source: source.id,
        field: "dimension",
        op: "count",
        label: count,
      },
    ],
    widgets: [],
  };
  draft.widgets.push({ ...newWidget(draft, title), width: 12 });
  return draft;
};

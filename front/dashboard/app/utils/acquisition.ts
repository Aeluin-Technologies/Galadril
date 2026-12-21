import { record, text } from "#shared/records.ts";

const invalid = (): never => {
  throw new Error("Invalid acquisition projection");
};
const list = <T>(value: unknown, parse: (item: unknown) => T): T[] =>
  Array.isArray(value) ? value.map((item: unknown) => parse(item)) : invalid();
const flag = (value: unknown) =>
  typeof value === "boolean" ? value : invalid();
const count = (value: unknown, max: number) =>
  typeof value === "number" &&
  Number.isInteger(value) &&
  value >= 1 &&
  value <= max
    ? value
    : invalid();
const choice = <const T extends string>(value: unknown, values: T[]) =>
  values.find((item) => item === value) ?? invalid();
const classification = (value: unknown) =>
  choice(value, ["public", "internal", "restricted"]);
const slug = (value: unknown) =>
  typeof value === "string" && /^[a-z][a-z0-9_-]{0,62}$/.test(value)
    ? value
    : invalid();

const connector = (value: unknown) => {
  const item = record(value);
  return {
    id: text(item.id),
    title: text(item.title),
    version: text(item.version),
    description: text(item.description),
    installed: flag(item.installed),
    authorized: flag(item.authorized),
    qualified: flag(item.qualified),
    jvm: flag(item.jvm),
    native: flag(item.native),
    connections: list(item.connections, (value) => {
      const connection = record(value);
      return {
        id: slug(connection.id),
        group: text(connection.group),
        minIntervalSeconds: count(connection.minIntervalSeconds, 86400),
        retentionDays: count(connection.retentionDays, 3650),
        purpose: slug(connection.purpose),
        classification: classification(connection.classification),
        selections: list(connection.selections, slug),
      };
    }),
    parameters: list(item.parameters, (value) => {
      const parameter = record(value);
      return {
        name: text(parameter.name),
        kind: text(parameter.kind),
        required: flag(parameter.required),
      };
    }),
  };
};

const binding = (value: unknown) => {
  const item = record(value);
  return {
    group: text(item.group),
    pipelineId: text(item.pipelineId),
    revisionId: text(item.revisionId),
    sourceId: text(item.sourceId),
    ontologyId: text(item.ontologyId),
    symbolKey: text(item.symbolKey),
  };
};

const specification = (value: unknown) => {
  const item = record(value);
  const fileName = text(item.fileName);
  if (
    !/^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$/.test(fileName) ||
    fileName.endsWith(".") ||
    fileName.includes("..")
  )
    invalid();
  return {
    ...binding(item),
    connector: slug(item.connector),
    catalogVersion: text(item.catalogVersion),
    connection: slug(item.connection),
    selection: slug(item.selection),
    classification: classification(item.classification),
    purpose: slug(item.purpose),
    mediaType: text(item.mediaType),
    fileName,
    intervalSeconds: count(item.intervalSeconds, 86400),
    retentionDays: count(item.retentionDays, 3650),
  };
};

/** Only project public catalog metadata, approved choices and bounded status codes. */
export const acquisitionView = (value: unknown) => {
  const view = record(value);
  return {
    revision: text(view.revision),
    catalog: list(view.catalog, connector),
    destinations: list(view.destinations, (value) => ({
      ...binding(value),
      mediaTypes: list(record(value).mediaTypes, text),
    })),
    items: list(view.items, (value) => {
      const item = record(value);
      return {
        id: slug(item.id),
        version: text(item.version),
        spec: item.spec === null ? null : specification(item.spec),
        state: choice(item.state, [
          "draft",
          "validated",
          "active",
          "suspended",
          "revoked",
          "deleted",
        ]),
        status: choice(item.status, [
          "idle",
          "testing",
          "ready",
          "running",
          "error",
          "unavailable",
        ]),
      };
    }),
  };
};

export type AcquisitionView = ReturnType<typeof acquisitionView>;
export type Source = AcquisitionView["items"][number];
export type Connector = AcquisitionView["catalog"][number];

export type Transition =
  "validate" | "test" | "activate" | "suspend" | "revoke" | "delete";
export type Change =
  | {
      id: string;
      action: "create" | "update";
      spec: ReturnType<typeof specification>;
    }
  | { id: string; action: Transition };

/** A queued probe runs without publishing. Editing invalidates prior validation. */
export const transitions = (source: Source): Transition[] => {
  switch (source.state) {
    case "draft":
      return source.spec ? ["validate", "revoke"] : ["revoke"];
    case "validated":
    case "suspended":
      return !source.spec || source.status === "testing"
        ? ["revoke"]
        : ["test", "activate", "revoke"];
    case "active":
      return ["suspend", "revoke"];
    case "revoked":
      return ["delete"];
    case "deleted":
      return [];
  }
};

/** Pin the whole Registry binding. Never join revisions by display name or array index. */
export const destinationKey = (item: ReturnType<typeof binding>) =>
  JSON.stringify(binding(item));

export interface Draft {
  id: string;
  connector: string;
  connection: string;
  destination: string;
  selection: string;
  mediaType: string;
  fileName: string;
  intervalSeconds: number;
  retentionDays: number;
}

interface SourceSelect {
  key: "connection" | "selection" | "destination" | "mediaType";
  label: "connection" | "selection" | "destination" | "type";
  options: { label: string; value: string }[];
}

interface SourceNumber {
  key: "intervalSeconds" | "retentionDays";
  label: "interval" | "retention";
  min: number;
  max: number;
}

const bindings = (view: AcquisitionView, draft: Draft) => {
  const selected = view.catalog.find(
    (item) => item.id === draft.connector && item.authorized && item.installed,
  );
  const connection = selected?.connections.find(
    (item) => item.id === draft.connection,
  );
  const destinations = view.destinations.filter(
    (item) => item.group === connection?.group,
  );
  const destination = destinations.find(
    (item) => destinationKey(item) === draft.destination,
  );
  return { selected, connection, destinations, destination };
};

const options = (values: string[] = []) =>
  values.map((value) => ({ label: value, value }));

/** Generate only grant-scoped controls. Operator parameters cannot add inputs to the write contract. */
export const sourceControls = (view: AcquisitionView, draft: Draft) => {
  const { selected, connection, destinations, destination } = bindings(
    view,
    draft,
  );
  const selects: SourceSelect[] = [];
  const numbers: SourceNumber[] = [];
  if (selected) {
    selects.push(
      {
        key: "connection",
        label: "connection",
        options: options(selected.connections.map((item) => item.id)),
      },
      {
        key: "selection",
        label: "selection",
        options: options(connection?.selections),
      },
      {
        key: "destination",
        label: "destination",
        options: destinations.map((item) => ({
          label: [
            item.pipelineId,
            item.ontologyId,
            item.symbolKey,
            item.sourceId,
            item.revisionId,
          ].join(" · "),
          value: destinationKey(item),
        })),
      },
      {
        key: "mediaType",
        label: "type",
        options: options(destination?.mediaTypes),
      },
    );
  }
  if (connection) {
    numbers.push(
      {
        key: "intervalSeconds",
        label: "interval",
        min: connection.minIntervalSeconds,
        max: 86400,
      },
      {
        key: "retentionDays",
        label: "retention",
        min: 1,
        max: connection.retentionDays,
      },
    );
  }
  return {
    selects,
    numbers,
    connection,
    destination,
    missingDestination: !!connection && !destinations.length,
  };
};

/** Generate the write contract exclusively from choices still in this tenant projection. */
export const saveDraft = (
  view: AcquisitionView,
  draft: Draft,
  existing?: Source,
): Change | undefined => {
  const { selected, connection, destination } = bindings(view, draft);
  if (
    !selected ||
    !connection ||
    !destination ||
    draft.intervalSeconds < connection.minIntervalSeconds ||
    draft.retentionDays > connection.retentionDays ||
    !connection.selections.includes(draft.selection) ||
    !destination.mediaTypes.includes(draft.mediaType) ||
    (existing
      ? !existing.spec || existing.id !== draft.id
      : view.items.some((item) => item.id === draft.id))
  )
    return;
  try {
    return {
      action: existing ? "update" : "create",
      id: slug(draft.id),
      spec: specification({
        ...draft,
        ...binding(destination),
        catalogVersion: selected.version,
        classification: connection.classification,
        purpose: connection.purpose,
      }),
    };
  } catch {
    return;
  }
};

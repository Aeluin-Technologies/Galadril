/** A tenant projection shared by the pure contract and production shell tests. */
export const destination = {
  group: "lab",
  pipelineId: "samples",
  revisionId: "r".repeat(32),
  sourceId: "raw",
  ontologyId: "observations",
  symbolKey: "observations::raw",
};
export const connector = {
  id: "archive",
  title: "Archive",
  description: "Published samples",
  installed: true,
  authorized: true,
  version: "v1",
  jvm: true,
  native: false,
  qualified: true,
  parameters: [{ name: "dataset", kind: "string", required: true }],
  connections: [
    {
      id: "lab-files",
      selections: ["weekly", "daily"],
      classification: "internal",
      group: "lab",
      minIntervalSeconds: 120,
      retentionDays: 30,
      purpose: "science",
    },
  ],
};
export const spec = {
  ...destination,
  connector: "archive",
  catalogVersion: "v1",
  connection: "lab-files",
  selection: "daily",
  intervalSeconds: 300,
  retentionDays: 30,
  purpose: "science",
  fileName: "results.csv",
  mediaType: "text/csv",
  classification: "internal",
};

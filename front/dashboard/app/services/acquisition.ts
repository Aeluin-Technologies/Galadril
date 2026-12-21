import { record, records } from "#shared/records.ts";
import { acquisitionView, type Change } from "~/utils/acquisition";

/** Never replay a rejected write. Only closed recovery hints may reach the caller. */
export class SourceRejection extends Error {
  readonly reason: "conflict" | "quota" | "transition";
  constructor(reason: "conflict" | "quota" | "transition") {
    super("Source operation rejected");
    this.reason = reason;
  }
}

const projection = `{
  revision
  catalog {
    id title version description installed authorized qualified jvm native
    parameters { name kind required }
    connections {
      id group selections classification purpose retentionDays minIntervalSeconds
    }
  }
  destinations { group pipelineId revisionId sourceId ontologyId symbolKey mediaTypes }
  items {
    id version state status
    spec {
      connector catalogVersion connection selection intervalSeconds group
      pipelineId revisionId sourceId ontologyId symbolKey fileName mediaType
      classification purpose retentionDays
    }
  }
}`;

/** Avoid caching private projections. A rejected operation never returns server diagnostics. */
export const requestSources = async (
  signal: AbortSignal,
  command?: Change & { expectedRevision: string },
) => {
  const query = command
    ? `mutation ChangeAcquisitionSource($id:String!,$action:String!,$expectedRevision:String!,$spec:AcquisitionSpecInput){
      changeAcquisitionSource(id:$id,action:$action,expectedRevision:$expectedRevision,spec:$spec) ${projection}
    }`
    : `query AcquisitionSources { acquisitionSources ${projection} }`;
  const response = await fetch("/graphql", {
    method: "POST",
    mode: "same-origin",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    signal: AbortSignal.any([signal, AbortSignal.timeout(30000)]),
    body: JSON.stringify({ query, variables: command ?? {} }),
  });
  if (!response.ok) throw new Error("Source request denied");
  const raw: unknown = await response.json();
  const result = record(raw);
  if (result.errors) {
    for (const error of records(result.errors)) {
      switch (record(error.extensions).code) {
        case "CONFLICT":
          throw new SourceRejection("conflict");
        case "SOURCE_QUOTA":
          throw new SourceRejection("quota");
        case "SOURCE_TRANSITION":
          throw new SourceRejection("transition");
      }
    }
    throw new Error("Source operation rejected");
  }
  return acquisitionView(
    record(result.data)[
      command ? "changeAcquisitionSource" : "acquisitionSources"
    ],
  );
};

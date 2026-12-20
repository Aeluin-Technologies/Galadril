import { transferTicket, uploadFailure } from "./uploadTransport.ts";
import { record, records, text } from "../../shared/records.ts";
import { UploadError, type AllowedFormat, type UploadPlan } from "./upload.ts";

export interface Destination {
  scope: "library" | "project" | "temporary" | "pipeline";
  destination: string;
  pipelineId: string | null;
  revisionId: string | null;
  sourceId: string | null;
  capabilityId: string | null;
  capabilityVersion: string | null;
  groupId: string | null;
  formats: AllowedFormat[];
  metadata: string[];
  effects: string[];
}
const required = (value: unknown) => {
  if (typeof value !== "string" || !value.trim())
    throw new UploadError("contract");
  return value;
};
const list = (value: unknown): string[] => {
  if (!Array.isArray(value)) throw new UploadError("contract");
  return value.map(required);
};
const destination = (item: Record<string, unknown>): Destination => {
  const { scope, maxBytes } = item;
  if (
    (scope !== "library" &&
      scope !== "project" &&
      scope !== "temporary" &&
      scope !== "pipeline") ||
    typeof maxBytes !== "number" ||
    !Number.isSafeInteger(maxBytes) ||
    maxBytes <= 0 ||
    maxBytes > 33554432
  )
    throw new UploadError("contract");
  const field = (value: unknown) =>
    scope === "pipeline" ? required(value) : null;
  const formats = records(item.formats).map((format) => ({
    mime: required(format.mediaType),
    extensions: list(format.extensions),
    maxBytes,
  }));
  const metadata = list(item.metadata);
  const extensions = formats.flatMap((format) => format.extensions);
  if (
    !formats.length ||
    formats.length > 16 ||
    formats.some(
      (format) =>
        !format.extensions.length ||
        format.extensions.length > 16 ||
        !/^[a-z0-9.+_-]+\/[a-z0-9.+_-]+$/.test(format.mime),
    ) ||
    extensions.some((ext) => !/^[a-z0-9]{1,16}$/.test(ext)) ||
    new Set(extensions).size !== extensions.length ||
    metadata.length > 32 ||
    metadata.some((key) => !/^[a-zA-Z0-9._-]{1,64}$/.test(key)) ||
    new Set(metadata).size !== metadata.length
  )
    throw new UploadError("contract");
  return {
    scope,
    destination: required(item.destination),
    groupId: field(item.groupId),
    pipelineId: field(item.pipelineId),
    sourceId: field(item.sourceId),
    capabilityId:
      item.capabilityId == null ? null : required(item.capabilityId),
    capabilityVersion:
      item.capabilityVersion == null ? null : required(item.capabilityVersion),
    revisionId: field(item.revisionId),
    formats,
    metadata,
    effects: list(item.effects),
  };
};

const request = async (
  query: string,
  variables: Record<string, unknown>,
  signal?: AbortSignal,
) => {
  const response = record(
    await $fetch<unknown>("/graphql", {
      method: "POST",
      credentials: "same-origin",
      signal,
      timeout: 60000,
      body: { query, variables },
    }),
  );
  const errors = records(response.errors);
  if (errors.length)
    throw uploadFailure(
      errors.map((error) => {
        const code = record(error.extensions).code;
        return typeof code === "string" ? code : "";
      }),
    );
  return record(response.data);
};

/** Published destinations are contextual. The signature is issued only after selection and hashing. */
export const uploadDestinations = async (
  signal: AbortSignal,
  group: string | null = null,
) => {
  const data = await request(
    "query UploadDestinations($group:String){ uploadDestinations(groupId:$group){destination scope groupId pipelineId revisionId sourceId capabilityId capabilityVersion formats {mediaType extensions} maxBytes metadata effects} }",
    { group },
    signal,
  );
  signal.throwIfAborted();
  return records(data.uploadDestinations).map(destination);
};

export const uniqueDestination = (matches: Destination[]) => {
  const [target] = matches;
  if (!target || matches.length !== 1) throw new UploadError("contract");
  return target;
};

export const rawUpload = (
  target: Destination,
  name: string,
  values: readonly string[],
  onReady: () => void,
  signal?: AbortSignal,
  requestId?: string,
): UploadPlan => {
  const { pipelineId, revisionId, sourceId, groupId: group } = target;
  const operation = requestId ?? crypto.randomUUID();
  const metadata = target.metadata.map((key, index) => ({
    name: key,
    value: required(values[index]),
  }));
  return {
    destination: target.destination,
    formats: target.formats,
    portableName: true,
    requestId: operation,
    signal,
    reserve: async (input, signal) => {
      const result = await request(
        "mutation RequestStaging($group:String,$declaration:UploadDeclaration!){requestStagingUpload(groupId:$group,declaration:$declaration){stageStatus uploadUrl stagingKey headers{name value}}}",
        {
          group,
          declaration: { ...input, pipelineId, revisionId, sourceId, metadata },
        },
        signal,
      );
      const ticket = record(result.requestStagingUpload);
      if (!Array.isArray(ticket.headers)) throw new UploadError("contract");
      const id = required(ticket.stagingKey);
      if (ticket.stageStatus !== "reserved") {
        if (
          !["verifying", "promoting", "admitted"].includes(
            required(ticket.stageStatus),
          ) ||
          ticket.uploadUrl !== "" ||
          ticket.headers.length !== 0
        )
          throw new UploadError("contract");
        return { id, transferred: true };
      }
      return transferTicket(
        id,
        required(ticket.uploadUrl),
        records(ticket.headers).map((header) => ({
          name: text(header.name),
          value: text(header.value),
        })),
        input,
        "raw",
      );
    },
    admit: async (key, signal) => {
      try {
        const result = await request(
          "mutation($group:String,$key:String!,$name:String!){completeUpload(groupId:$group,stagingKey:$key,targetName:$name)}",
          { group, key, name },
          signal,
        );
        required(result.completeUpload);
      } catch (error) {
        signal.throwIfAborted();
        if (
          error instanceof UploadError &&
          ["denied", "quota", "contract", "rejected"].includes(error.issue)
        )
          throw error;
        const result = await request(
          "query UploadStatus($key:String!){uploadStatus(stagingKey:$key){state}}",
          { key },
          signal,
        );
        const state = record(result.uploadStatus).state;
        if (state === "cancelled" || state === "rejected")
          throw new UploadError("rejected");
        if (state !== "admitted") throw new UploadError("network");
      }
      signal.throwIfAborted();
      return { id: operation, notify: onReady };
    },
    discard: async (key) => {
      await request("mutation($key:String!){cancelUpload(stagingKey:$key)}", {
        key,
      });
    },
  };
};

import type { ExtensionRelease } from "~/utils/extension-ui";
import { record, text } from "../../shared/records.ts";

const query =
  "query Instances($capabilityId:String!,$version:String!,$revision:String!,$workspaceId:String!,$request:JSON!){pluginContext(capabilityId:$capabilityId,version:$version,revision:$revision,workspaceId:$workspaceId,request:$request)}";
const mutation =
  "mutation SaveInstance($capabilityId:String!,$version:String!,$revision:String!,$workspaceId:String!,$request:JSON!){commitPluginInstance(capabilityId:$capabilityId,version:$version,revision:$revision,workspaceId:$workspaceId,request:$request)}";

export class InputRejected extends Error {}
export class RevisionConflict extends Error {}

const reserve =
  "mutation ReserveInstance($capabilityId:String!,$version:String!,$revision:String!,$workspaceId:String!,$symbol:String!){reservePluginInstance(capabilityId:$capabilityId,version:$version,revision:$revision,workspaceId:$workspaceId,symbol:$symbol)}";
/** Send protected variables directly, outside the application cache. */
export const exchange = async (
  release: ExtensionRelease,
  scope: { workspaceId: string },
  signal: AbortSignal,
  request: Record<string, unknown>,
  action: "read" | "write" | "reserve" = "read",
): Promise<unknown> => {
  const { capabilityId, version, revision } = release;
  const response = record(
    await $fetch<unknown>("/graphql", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      retry: 0,
      timeout: 30000,
      signal,
      body: {
        query:
          action === "reserve"
            ? reserve
            : action === "write"
              ? mutation
              : query,
        variables: {
          capabilityId,
          version,
          revision,
          workspaceId: scope.workspaceId,
          ...(action === "reserve"
            ? { symbol: request.symbol }
            : { request: JSON.stringify(request) }),
        },
      },
    }),
  );
  signal.throwIfAborted();
  if (Array.isArray(response.errors) && response.errors.length) {
    const code = record(record(response.errors[0]).extensions).code;
    if (response.errors.length === 1 && code === "INSTANCE_INVALID")
      throw new InputRejected();
    if (response.errors.length === 1 && code === "INSTANCE_CONFLICT")
      throw new RevisionConflict();
    throw new Error("Instance unavailable");
  }
  if (action === "reserve") {
    const id = text(record(response.data).reservePluginInstance);
    if (!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id))
      throw new Error("Missing reservation");
    return id;
  }
  return JSON.parse(
    text(
      record(response.data)[
        action === "write" ? "commitPluginInstance" : "pluginContext"
      ],
    ),
  );
};

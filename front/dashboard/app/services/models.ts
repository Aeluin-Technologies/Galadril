import { record } from "#shared/records.ts";
import {
  parseModelView,
  discoveredModels,
  parseResolution,
  parseUsage,
  type ModelView,
  type ProviderConnection,
} from "~/utils/model-profile";

const post = async (
  path: string,
  payload: object,
  signal: AbortSignal,
  timeout = 30000,
) => {
  const response = await fetch(path, {
    method: "POST",
    mode: "same-origin",
    credentials: "same-origin",
    redirect: "error",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    signal: AbortSignal.any([signal, AbortSignal.timeout(timeout)]),
    body: JSON.stringify(payload),
  });
  if (!response.ok) throw new Error("Model operation rejected");
  const raw: unknown = await response.json();
  return record(raw);
};

const graphql = async (
  query: string,
  variables: object,
  signal: AbortSignal,
  timeout?: number,
) => {
  const response = await post(
    "/graphql",
    { query, variables },
    signal,
    timeout,
  );
  if (response.errors) throw new Error("Model operation rejected");
  return record(response.data);
};

/** No credential value is cached, sent to GraphQL or returned to the caller. */
export const modelApi = {
  read: async (platform: boolean, signal: AbortSignal) =>
    parseModelView(
      (
        await graphql(
          "query ModelProfile($platform:Boolean!){modelProfile(platform:$platform)}",
          { platform },
          signal,
        )
      ).modelProfile,
    ),
  save: async (platform: boolean, view: ModelView, signal: AbortSignal) =>
    parseModelView(
      (
        await graphql(
          "mutation SaveModelProfile($platform:Boolean!,$profile:String!,$expected:String){saveModelProfile(platform:$platform,profile:$profile,expected:$expected)}",
          {
            platform,
            profile: JSON.stringify(view.profile),
            expected: view.revision,
          },
          signal,
          905000,
        )
      ).saveModelProfile,
    ),
  resolve: async (capability: string, slot: string, signal: AbortSignal) =>
    parseResolution(
      (
        await graphql(
          "query ResolveModel($capability:String!,$slot:String!){resolveModel(capability:$capability,slot:$slot)}",
          { capability, slot },
          signal,
        )
      ).resolveModel,
    ),
  usage: async (signal: AbortSignal) =>
    parseUsage(
      (await graphql("query ModelUsage{modelUsage}", {}, signal)).modelUsage,
    ),
  discover: async (
    platform: boolean,
    connection: string,
    signal: AbortSignal,
  ) =>
    discoveredModels(
      (
        await graphql(
          "query Discover($platform:Boolean!,$connection:String!){discoverProviderModels(platform:$platform,connection:$connection)}",
          { platform, connection },
          signal,
        )
      ).discoverProviderModels,
    ),
  probe: async (platform: boolean, connection: string, signal: AbortSignal) => {
    const data = await graphql(
      "mutation Probe($platform:Boolean!,$connection:String!){testModelConnection(platform:$platform,connection:$connection)}",
      { platform, connection },
      signal,
    );
    if (data.testModelConnection !== true)
      throw new Error("Connection unavailable");
  },
  credential: async (
    platform: boolean,
    connection: ProviderConnection,
    signal: AbortSignal,
    command: {
      secret?: string;
      expected_revision?: number;
      expires_at?: number;
    },
  ) => {
    const result = await post(
      "/model-credentials/v1",
      { platform, connection, ...command },
      signal,
    );
    if (
      result.reference !== connection.credential ||
      typeof result.revision !== "number" ||
      !Number.isSafeInteger(result.revision) ||
      result.revision < 1
    )
      throw new Error("Invalid credential receipt");
    return result.revision;
  },
};

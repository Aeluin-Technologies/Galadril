import { pinnedInputs, type ScopeRequest } from "~/utils/boards/scope";
import { SpanStatusCode, trace } from "@opentelemetry/api";
import { LiveReads } from "~/utils/boards/reads";
import {
  parseDashboard,
  parseDashboards,
  parseSnapshot,
  type Definition,
  type Snapshot,
} from "~/utils/analytics/index";
import { parseExtensionUi } from "~/utils/extension-ui";
import { parseObject, record, records, text } from "../../shared/records";

type Variables = Record<string, string | number | boolean | null>;
/** A workspace owns all pending work. Data and selection values never enter telemetry. */
export const useAnalyticalApi = () => {
  const reads = new LiveReads();
  const cancel = () => reads.cancel();
  onDeactivated(cancel);
  onBeforeUnmount(cancel);
  const request = (field: string, query: string, variables: Variables) => {
    const key = query.startsWith("mutation")
      ? crypto.randomUUID()
      : JSON.stringify([field, variables]);
    return reads.read(key, async (signal) => {
      const span = trace
        .getTracer("galadril.dashboard")
        .startSpan("analytics.request", {
          attributes: { "graphql.operation.name": field },
        });
      try {
        const raw = await $fetch<unknown>("/graphql", {
          method: "POST",
          body: { query, variables },
          credentials: "same-origin",
          signal,
          retry: 0,
          timeout: 32000,
        });
        const payload = record(raw);
        const errors = records(payload.errors);
        if (errors.length) {
          const codes = errors.map((error) => record(error.extensions).code);
          throw new Error(
            codes.includes("CONFLICT") ? "CONFLICT" : "UNAVAILABLE",
          );
        }
        const value = record(payload.data)[field];
        if (field === "extensionUi" && Array.isArray(value))
          return JSON.stringify(value);
        return text(value);
      } catch (error) {
        span.setStatus({ code: SpanStatusCode.ERROR });
        throw error;
      } finally {
        span.end();
      }
    });
  };
  const list = async (after: string | null = null) =>
    parseDashboards(
      await request(
        "analyticalDashboards",
        "query($after:String,$limit:Int){analyticalDashboards(after:$after,limit:$limit)}",
        { after, limit: 20 },
      ),
    );
  const watermark = (previous?: Snapshot) =>
    JSON.stringify(
      Object.fromEntries(
        Object.entries(previous?.sources ?? {}).map(([id, item]) => [
          id,
          item.snapshot,
        ]),
      ),
    );
  const read = async (
    id: string,
    revision: string | null = null,
    previous?: Snapshot,
    metadataOnly = false,
  ) => {
    const raw = await request(
      "analyticalDashboard",
      "query($id:String!,$revision:String,$known:String){analyticalDashboard(id:$id,revision:$revision,known:$known)}",
      { id, revision, known: metadataOnly ? null : watermark(previous) },
    );
    const envelope = parseObject(raw);
    const item = parseDashboard(metadataOnly ? envelope : envelope.dashboard);
    if (item.id !== id || (revision && item.revision !== revision))
      throw new Error("WRONG_REVISION");
    const data = metadataOnly
      ? undefined
      : parseSnapshot(envelope.projection, item.definition, previous);
    return { item, data };
  };
  const save = async (
    id: string,
    definition: Definition,
    shared: boolean,
    expected: string | null,
  ) => {
    const item = parseDashboard(
      await request(
        "saveAnalyticalDashboard",
        "mutation($id:String!,$definition:String!,$shared:Boolean!,$expected:String){saveAnalyticalDashboard(id:$id,definition:$definition,shared:$shared,expected:$expected)}",
        { id, definition: JSON.stringify(definition), shared, expected },
      ),
    );
    if (item.id !== id || !item.owned) throw new Error("INVALID_SAVE");
    return item;
  };
  const load = async (definition: Definition, previous?: Snapshot) => {
    const known = previous ? watermark(previous) : null;
    const raw = await request(
      "analyticalSnapshot",
      "query($definition:String!,$known:String){analyticalSnapshot(definition:$definition,known:$known)}",
      { definition: JSON.stringify(definition), known },
    );
    return parseSnapshot(raw, definition, previous);
  };
  const templates = async () =>
    parseExtensionUi(await request("extensionUi", "{extensionUi}", {})).flatMap(
      (release) =>
        (release.frontend.analytics?.dashboards ?? []).map((item) => ({
          ...item,
          provider: release.capabilityId,
          version: release.version,
        })),
    );
  const scope = async (
    definition: Definition,
    snapshot: Snapshot,
    selection: ScopeRequest[],
  ) => {
    const result = parseObject(
      await request(
        "analyticalScope",
        "query($definition:String!,$snapshot:String!,$selection:String!){analyticalScope(definition:$definition,snapshot:$snapshot,selection:$selection)}",
        {
          definition: JSON.stringify(definition),
          snapshot: snapshot.snapshot,
          selection: JSON.stringify(selection),
        },
      ),
    );
    return pinnedInputs(definition, snapshot, selection, result);
  };
  return { list, read, save, load, templates, scope, cancel };
};

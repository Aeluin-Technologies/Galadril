import type { BusinessContext, ExtensionRelease } from "~/utils/extension-ui";
import {
  instanceBody,
  instanceContext,
  type LinkedRecord,
  instanceDraft,
  instanceValue,
  parseInstanceSchema,
  parseInstances,
  type InstanceDraft,
  type InstanceRow,
  type InstanceSchema,
  type InstanceScope,
} from "~/utils/plugin-instances";
import { record, text } from "../../shared/records.ts";

const query =
  "query Instances($capabilityId:String!,$version:String!,$revision:String!,$workspaceId:String!,$request:JSON!){pluginContext(capabilityId:$capabilityId,version:$version,revision:$revision,workspaceId:$workspaceId,request:$request)}";
const mutation =
  "mutation SaveInstance($capabilityId:String!,$version:String!,$revision:String!,$workspaceId:String!,$request:JSON!){commitPluginInstance(capabilityId:$capabilityId,version:$version,revision:$revision,workspaceId:$workspaceId,request:$request)}";

class InputRejected extends Error {}
class RevisionConflict extends Error {}

/** Send protected variables directly, outside the application cache. */
const exchange = async (
  release: ExtensionRelease,
  scope: InstanceScope,
  signal: AbortSignal,
  request: Record<string, unknown>,
  write = false,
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
        query: write ? mutation : query,
        variables: {
          capabilityId,
          version,
          revision,
          workspaceId: scope.workspaceId,
          request: JSON.stringify(request),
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
  return JSON.parse(
    text(
      record(response.data)[write ? "commitPluginInstance" : "pluginContext"],
    ),
  );
};

/** Local to one page and one release. KeepAlive and authority changes erase drafts and rows. */
export const usePluginInstances = (props: {
  release: ExtensionRelease;
  context: BusinessContext;
}) => {
  const { session } = useAccount();
  const { releases, refresh } = useNuxtApp().$extensionUi;
  const workspaceId = ref("");
  const proposedId = ref("");
  const symbol = ref(props.context.roots[0] ?? "");
  const schema = shallowRef<InstanceSchema>();
  const rows = shallowRef<InstanceRow[]>([]);
  const linked = shallowRef<LinkedRecord[]>([]);
  const cursor = ref<string>();
  const draft = ref<InstanceDraft>();
  const filter = ref("");
  const value = ref("");
  const pending = ref(false);
  const status = ref<"idle" | "unavailable" | "invalid" | "saved" | "conflict">(
    "idle",
  );
  let controller: AbortController | undefined;
  const clear = () => {
    controller?.abort();
    controller = undefined;
    proposedId.value = "";
    draft.value = undefined;
    schema.value = undefined;
    rows.value = [];
    linked.value = [];
    cursor.value = undefined;
    filter.value = "";
    value.value = "";
    pending.value = false;
    status.value = "idle";
  };
  watch(
    [filter, value],
    () => {
      cursor.value = undefined;
      linked.value = [];
    },
    { flush: "sync" },
  );
  const reset = () => {
    clear();
    workspaceId.value = "";
    symbol.value = props.context.roots[0] ?? "";
  };
  watch([workspaceId, symbol], clear, { flush: "sync" });
  watch(
    [
      () => props.release,
      () => releases.value.includes(props.release),
      () => session.value?.tenant,
      () => session.value?.subject,
    ],
    reset,
    { flush: "sync" },
  );
  onDeactivated(reset);
  onBeforeUnmount(reset);

  const edit = (row?: InstanceRow) => {
    if (!schema.value || pending.value) return;
    status.value = "idle";
    linked.value = [];
    draft.value = instanceDraft(schema.value, row);
    if (!row) draft.value.id = proposedId.value;
  };

  const execute = async (
    operation: "load" | "save" | "more" | "context",
    row?: InstanceRow,
  ) => {
    const write = operation === "save";
    if (pending.value || (write && !draft.value)) return;
    const current = session.value;
    if (!current || !releases.value.includes(props.release)) {
      reset();
      return;
    }
    const scope = {
      tenant: current.tenant,
      subject: current.subject,
      revision: props.release.revision,
      workspaceId: workspaceId.value,
      symbol: symbol.value,
    };
    const request = new AbortController();
    controller = request;
    const { signal } = request;
    pending.value = true;
    status.value = "idle";
    linked.value = [];
    try {
      if (operation === "context" && row) {
        const result = await exchange(props.release, scope, signal, {
          operation: "context",
          instance_id: row.id,
        });
        if (signal.aborted) return;
        const projection = instanceContext(
          result,
          props.context,
          scope,
          row.id,
        );
        const root = projection[0];
        if (
          root?.revision !== row.revision ||
          root.sha256 !== schema.value?.definition.sha256
        )
          throw new Error("Context changed");
        linked.value = projection;
        return;
      }
      const latest = await exchange(props.release, scope, signal, {
        operation: "describe",
        symbol: scope.symbol,
      });
      if (signal.aborted) return;
      const next = parseInstanceSchema(latest, props.context, scope.symbol);
      if (write && draft.value) {
        if (
          JSON.stringify(schema.value?.definition) !==
          JSON.stringify(next.definition)
        )
          throw new Error("Definition changed");
        const editing = draft.value;
        const command = {
          request_id: crypto.randomUUID(),
          instance_id: editing.id,
          expected_revision: editing.revision,
          state: "active",
          definition: next.definition,
          body: validated(() => instanceBody(editing)),
        };
        const response = await exchange(
          props.release,
          scope,
          signal,
          command,
          true,
        );
        if (signal.aborted) return;
        const [saved] = parseInstances([response], props.context, scope, next);
        if (saved?.id !== editing.id || saved.revision !== editing.revision + 1)
          throw new Error("Unconfirmed revision");
        proposedId.value = "";
        draft.value = undefined;
        filter.value = "";
        value.value = "";
        status.value = "saved";
      }
      const selected = next.fields.find((field) => field.name === filter.value);
      const fields = selected
        ? {
            [selected.name]: validated(() =>
              instanceValue(selected.type, value.value),
            ),
          }
        : {};
      const response = await exchange(props.release, scope, signal, {
        operation: "search",
        symbol: scope.symbol,
        fields,
        limit: props.context.maxNodes,
        after: operation === "more" ? cursor.value : undefined,
      });
      if (signal.aborted) return;
      rows.value = parseInstances(response, props.context, scope, next);
      schema.value = next;
      cursor.value =
        rows.value.length === props.context.maxNodes
          ? rows.value.at(-1)?.id
          : undefined;
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof InputRejected) status.value = "invalid";
      else if (error instanceof RevisionConflict) status.value = "conflict";
      else {
        const attemptedId = draft.value?.revision === 0 ? draft.value.id : "";
        clear();
        proposedId.value = attemptedId;
        status.value = "unavailable";
        void refresh();
      }
    } finally {
      if (controller === request) {
        controller = undefined;
        pending.value = false;
      }
    }
  };
  return {
    workspaceId,
    symbol,
    schema,
    rows,
    linked,
    cursor,
    draft,
    filter,
    value,
    pending,
    status,
    edit,
    execute,
  };
};

const validated = <T>(parse: () => T): T => {
  try {
    return parse();
  } catch {
    throw new InputRejected();
  }
};

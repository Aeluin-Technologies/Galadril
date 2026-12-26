import type { SavedProof } from "~/utils/plugin-knowledge";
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
} from "~/utils/plugin-instances";
import { exchange, InputRejected, RevisionConflict } from "~/utils/plugin-api";
import { text } from "../../shared/records.ts";

/** Local to one page and one release. KeepAlive and authority changes erase drafts and rows. */
export const usePluginInstances = (props: {
  release: ExtensionRelease;
  context: BusinessContext;
  entryId: string;
}) => {
  const { session } = useAccount();
  const { releases, refresh } = useNuxtApp().$extensionUi;
  const initialSymbol = () =>
    [...props.context.roots, ...props.context.relations].find(
      (name) => name.toLowerCase() === props.entryId,
    ) ??
    props.context.roots[0] ??
    "";
  const workspaceId = ref(props.release.installationId);
  const proposedId = ref("");
  const symbol = ref(initialSymbol());
  const schema = shallowRef<InstanceSchema>();
  const rows = shallowRef<InstanceRow[]>([]);
  const linked = shallowRef<LinkedRecord[]>([]);
  const savedProof = shallowRef<SavedProof>();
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
    savedProof.value = undefined;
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
      savedProof.value = undefined;
      linked.value = [];
    },
    { flush: "sync" },
  );
  const reset = () => {
    clear();
    workspaceId.value = props.release.installationId;
    symbol.value = initialSymbol();
  };
  watch([workspaceId, symbol], clear, { flush: "sync" });
  watch(
    [
      () => props.release,
      () => props.entryId,
      () => releases.value.includes(props.release),
      () => session.value?.tenant,
      () => session.value?.subject,
    ],
    reset,
    { flush: "sync" },
  );
  onDeactivated(reset);
  onBeforeUnmount(reset);

  const denied = () => {
    clear();
    status.value = "unavailable";
    void refresh();
  };
  const edit = (row?: InstanceRow) => {
    if (!schema.value || pending.value) return;
    status.value = "idle";
    linked.value = [];
    if (
      !row ||
      row.id !== savedProof.value?.instance ||
      row.revision !== savedProof.value?.revision
    )
      savedProof.value = undefined;
    draft.value = instanceDraft(schema.value, row);
    if (!row) draft.value.id = proposedId.value;
  };

  const execute = async (
    operation: "load" | "save" | "more" | "context" | "reserve",
    row?: InstanceRow,
  ) => {
    const write = operation === "save";
    if (pending.value || (write && !draft.value)) return;
    const current = session.value;
    if (!current || !releases.value.includes(props.release)) {
      reset();
      return;
    }
    if (
      !write &&
      (operation !== "context" || row?.id !== savedProof.value?.instance)
    )
      savedProof.value = undefined;
    const scope = {
      tenant: current.tenant,
      subject: current.subject,
      installationId: props.release.installationId,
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
      if (operation === "reserve") {
        const currentDraft = draft.value;
        if (!currentDraft || currentDraft.revision || currentDraft.id) return;
        const id = await exchange(
          props.release,
          scope,
          signal,
          { symbol: scope.symbol },
          "reserve",
        );
        if (!signal.aborted) currentDraft.id = text(id);
        return;
      }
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
          ...(editing.transfer ? { document_import: editing.transfer } : {}),
        };
        const response = await exchange(
          props.release,
          scope,
          signal,
          command,
          "write",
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
      savedProof.value = undefined;
      if (error instanceof InputRejected) status.value = "invalid";
      else if (error instanceof RevisionConflict) status.value = "conflict";
      else {
        const attemptedId = draft.value?.revision === 0 ? draft.value.id : "";
        denied();
        proposedId.value = attemptedId;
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
    savedProof,
    cursor,
    draft,
    filter,
    value,
    pending,
    status,
    edit,
    denied,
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

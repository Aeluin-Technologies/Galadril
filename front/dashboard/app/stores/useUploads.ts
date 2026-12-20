import { defineStore } from "pinia";
import { useEventListener } from "@vueuse/core";
import {
  TransferQueue,
  type TransferRow,
  type UploadPlan,
} from "~/services/upload";
import { uploadDestinations } from "~/services/ingestion";
import { browserPut } from "~/services/uploadTransport";
import { followProcessing } from "~/services/uploadProcessing";
import { usePengoloTransport } from "~/stores/usePengoloTransport";
import { indexingState } from "~/utils/pengolo";
import type { FileRecord } from "~/utils/pengolo-api";

/** Scope all in-flight work to the authenticated Studio session, independent of navigation. */
export const useUploads = defineStore("uploads", () => {
  const { session } = useAccount();
  const transport = usePengoloTransport();
  const scopes = new Map<
    string | null,
    { ids: Set<string>; schedule: () => void; stop: () => void }
  >();
  const rows = shallowRef<readonly TransferRow[]>([]);
  const queue = new TransferQueue((next) => {
    rows.value = next;
    for (const [project, scope] of scopes) {
      for (const id of scope.ids) if (!queue.tracks(id)) scope.ids.delete(id);
      if (!scope.ids.size) {
        scope.stop();
        scopes.delete(project);
      }
    }
  }, browserPut(useRuntimeConfig().public.uploadStorageOrigin));
  let controller = new AbortController();
  let requests: ReturnType<typeof uploadDestinations> | undefined;
  const clear = () => {
    controller.abort();
    controller = new AbortController();
    requests = undefined;
    queue.clear();
  };
  watch([() => session.value?.tenant, () => session.value?.subject], clear, {
    flush: "sync",
  });
  useEventListener(window, "pengolo-access-invalidated", clear);
  onScopeDispose(clear);
  const documents = () => {
    const signal = controller.signal;
    requests ??= uploadDestinations(signal).finally(() => {
      if (!signal.aborted) requests = undefined;
    });
    return requests;
  };
  const submit = (file: File, plan: UploadPlan) => queue.submit(file, plan);
  const clearTemporary = () => queue.clearTemporary();
  const dismiss = (id: string) => queue.dismiss(id);
  const retry = async (id: string) => {
    await queue.retry(id).catch(() => undefined);
  };
  const cancel = (id: string) => queue.cancel(id);
  const observe = (file: FileRecord) => {
    if (!queue.tracks(file.id) || file.data.temporarySession) return;
    const state = indexingState(file.data);
    const project = file.projectId;
    if (state.active) {
      let scope = scopes.get(project);
      if (!scope) {
        scope = {
          ids: new Set(),
          ...followProcessing(transport, project, observe, clear),
        };
        scopes.set(project, scope);
      }
      if (!scope.ids.has(file.id)) {
        scope.ids.add(file.id);
        scope.schedule();
      }
    } else scopes.get(project)?.ids.delete(file.id);
    // Admission may precede the first authorized retrieval job projection.
    if (!file.data.indexing && !file.data.retrieval) return;
    queue.track(
      file.id,
      state.stage === "completed"
        ? "indexed"
        : state.stage === "failed"
          ? "failed"
          : "processing",
    );
  };
  const processed = (request: string) => queue.track(request, "processed");
  return {
    rows,
    clearTemporary,
    documents,
    submit,
    dismiss,
    cancel,
    retry,
    observe,
    processed,
    clear,
  };
});

import { invalidatesWorkspace } from "~/utils/pengolo";
import {
  pengoloOperation,
  pengoloRequest,
  type FileRecord,
} from "~/utils/pengolo-api";
import type { createPengoloSocket } from "~/utils/pengolo-socket";

/** Coalesce library invalidations into at most one bounded snapshot per active scope. */
export const followProcessing = (
  transport: Pick<ReturnType<typeof createPengoloSocket>, "subscribe">,
  project: string | null,
  observe: (file: FileRecord) => void,
  revoke: () => void,
) => {
  const controller = new AbortController();
  const { signal } = controller;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let pending = false;
  let dirty = false;
  const refresh = async () => {
    if (signal.aborted || pending || document.visibilityState === "hidden")
      return;
    pending = true;
    dirty = false;
    try {
      const page = await pengoloRequest<{ items: FileRecord[] }>(
        pengoloOperation("Library"),
        { project, search: "", after: null },
        signal,
      );
      if (!signal.aborted)
        for (const file of page.items)
          if (file.projectId === project && file.data.status === "ready")
            observe(file);
    } catch {
      // Retain the last confirmed state. The next invalidation or tab activation refreshes it.
    } finally {
      pending = false;
      if (dirty) schedule();
    }
  };
  const schedule = () => {
    if (signal.aborted) return;
    dirty = true;
    if (pending || timer) return;
    timer = setTimeout(() => {
      timer = undefined;
      void refresh();
    }, 200);
  };
  document.addEventListener("visibilitychange", schedule, { signal });
  const stop = transport.subscribe(
    "transfer:" + crypto.randomUUID(),
    () => ({
      query: pengoloOperation("LibraryChanges"),
      variables: { project },
    }),
    schedule,
    (errors) => {
      if (!signal.aborted && invalidatesWorkspace(errors)) revoke();
    },
  );
  return {
    schedule,
    stop: () => {
      controller.abort();
      clearTimeout(timer);
      stop();
    },
  };
};

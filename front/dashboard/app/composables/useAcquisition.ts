import { requestSources, SourceRejection } from "~/services/acquisition";
import type { AcquisitionView, Change, Source } from "~/utils/acquisition";

/** Scope projections, unfinished edits and pending confirmations to the active account. */
export const useAcquisition = () => {
  const { administrator, session } = useAccount();
  const view = shallowRef<AcquisitionView>();
  const edit = shallowRef<{ source?: Source }>();
  const confirm = shallowRef<{ id: string; action: "revoke" | "delete" }>();
  const busy = ref(false);
  const message = ref("");
  let controller: AbortController | undefined;
  let active = false;
  const clear = () => {
    controller?.abort();
    controller = undefined;
    view.value = undefined;
    edit.value = undefined;
    confirm.value = undefined;
    busy.value = false;
    message.value = "";
  };
  const run = async (change?: Change) => {
    if (!active || !session.value || !administrator.value || busy.value) return;
    const current = view.value;
    if (change && !current) return;
    const request = new AbortController();
    controller = request;
    busy.value = true;
    message.value = "";
    try {
      const next = await requestSources(
        request.signal,
        change && current
          ? { ...change, expectedRevision: current.revision }
          : undefined,
      );
      if (request.signal.aborted) return;
      view.value = next;
      message.value =
        change?.action === "test" ? "queued" : change ? "saved" : "";
      edit.value = undefined;
      confirm.value = undefined;
    } catch (error) {
      if (request.signal.aborted) return;
      if (!change) clear();
      message.value = !change
        ? "loadFailed"
        : error instanceof SourceRejection
          ? error.reason
          : "failed";
    } finally {
      if (controller === request) {
        controller = undefined;
        busy.value = false;
      }
    }
  };
  const activate = () => {
    if (active) return;
    active = true;
    void run();
  };
  const deactivate = () => {
    active = false;
    clear();
  };
  watch(
    [administrator, () => session.value?.tenant, () => session.value?.subject],
    () => {
      clear();
      void run();
    },
    { flush: "sync" },
  );
  onMounted(activate);
  onActivated(activate);
  onDeactivated(deactivate);
  onBeforeUnmount(deactivate);
  return { view, edit, confirm, busy, message, run };
};

import { modelApi } from "~/services/models";
import type { ModelView, ModelProfile } from "~/utils/model-profile";

/** Drop all protected state on route, account, permission or scope changes. */
export const useModelProfile = (platform: Ref<boolean>) => {
  const { administrator, session } = useAccount();
  const view = shallowRef<ModelView>();
  const resolution = shallowRef<Awaited<ReturnType<typeof modelApi.resolve>>>();
  const usage = shallowRef<Awaited<ReturnType<typeof modelApi.usage>>>();
  const busy = ref(false);
  const status = ref("");
  let controller: AbortController | undefined;
  let active = false;
  const clear = () => {
    controller?.abort();
    controller = undefined;
    view.value = undefined;
    resolution.value = undefined;
    usage.value = undefined;
    status.value = "";
    busy.value = false;
  };
  const run = async <T>(
    operation: (signal: AbortSignal) => Promise<T>,
    accept: (data: T) => void,
    success = "",
  ) => {
    if (!active || !session.value || !administrator.value || busy.value) return;
    const request = new AbortController();
    controller = request;
    status.value = "";
    busy.value = true;
    try {
      const data = await operation(request.signal);
      if (!request.signal.aborted) {
        accept(data);
        status.value = success;
      }
    } catch {
      if (!request.signal.aborted) status.value = "failed";
    } finally {
      if (controller === request) {
        busy.value = false;
        controller = undefined;
      }
    }
  };
  const reload = () => {
    clear();
    void run(
      (signal) => modelApi.read(platform.value, signal),
      (data) => (view.value = data),
    );
  };
  const activate = () => {
    if (!active) {
      active = true;
      reload();
    }
  };
  const deactivate = () => {
    active = false;
    clear();
  };
  onMounted(activate);
  onActivated(activate);
  onDeactivated(deactivate);
  onBeforeUnmount(deactivate);
  watch(
    [
      platform,
      administrator,
      () => session.value?.tenant,
      () => session.value?.subject,
    ],
    reload,
    { flush: "sync" },
  );
  const save = (profile: ModelProfile) => {
    const current = view.value;
    if (!current) return;
    resolution.value = undefined;
    return run(
      (signal) =>
        modelApi.save(
          platform.value,
          { revision: current.revision, profile },
          signal,
        ),
      (data) => (view.value = data),
      "saved",
    );
  };
  const resolve = (capability: string, slot: string) => {
    resolution.value = undefined;
    return run(
      (signal) => modelApi.resolve(capability, slot, signal),
      (data) => (resolution.value = data),
    );
  };
  const loadUsage = () => run(modelApi.usage, (data) => (usage.value = data));
  const probe = (id: string) =>
    run(
      (signal) => modelApi.probe(platform.value, id, signal),
      () => undefined,
      "verified",
    );
  return {
    view,
    busy,
    status,
    save,
    reload,
    resolve,
    resolution,
    usage,
    loadUsage,
    probe,
  };
};

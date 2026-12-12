import type { AccountSession } from "~/composables/useAccount";
import { parseExtensionUi, type ExtensionRelease } from "~/utils/extension-ui";

/** Each application owns an in-memory catalog, never SSR payload or browser storage. */
export default defineNuxtPlugin((nuxt) => {
  const account = useState<AccountSession | null>(
    "account-session",
    () => null,
  );
  const scope = computed(() => {
    const current = account.value;
    return current &&
      !current.requiresPasskey &&
      current.tenant &&
      current.subject
      ? JSON.stringify([current.tenant, current.subject])
      : "";
  });
  const releases = shallowRef<ExtensionRelease[]>([]);
  const entries = computed(() => {
    const candidates = releases.value.flatMap((release) =>
      release.frontend.entries.map((entry) => ({
        entry,
        release,
        key: JSON.stringify([
          scope.value,
          release.capabilityId,
          release.version,
          release.revision,
          entry.id,
        ]),
      })),
    );
    const used = new Map<string, number>();
    for (const { entry } of candidates) {
      for (const path of [entry.route, ...entry.aliases].filter(
        (value): value is string => !!value,
      ))
        used.set(path, (used.get(path) ?? 0) + 1);
      if (entry.kind === "settings")
        used.set(entry.id, (used.get(entry.id) ?? 0) + 1);
    }
    return candidates.filter(
      ({ entry }) =>
        (entry.kind !== "settings" || used.get(entry.id) === 1) &&
        [entry.route, ...entry.aliases].every(
          (path) => !path || used.get(path) === 1,
        ),
    );
  });
  let request: AbortController | undefined;
  function clear() {
    request?.abort();
    request = undefined;
    releases.value = [];
  }
  async function refresh() {
    if (!scope.value || request) return;
    const controller = new AbortController();
    request = controller;
    try {
      const result = await $fetch<{
        data?: { extensionUi?: unknown };
        errors?: unknown[];
      }>("/graphql", {
        method: "POST",
        body: { query: "query StudioExtensions { extensionUi }" },
        credentials: "same-origin",
        cache: "no-store",
        timeout: 8000,
        retry: 0,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      const next = result.errors?.length
        ? []
        : parseExtensionUi(result.data?.extensionUi);
      if (JSON.stringify(next) !== JSON.stringify(releases.value))
        releases.value = next;
    } catch {
      if (!controller.signal.aborted) releases.value = [];
    } finally {
      if (request === controller) request = undefined;
    }
  }
  if (import.meta.client) {
    const reload = () => {
      clear();
      void refresh();
    };
    const recheck = () => {
      if (!document.hidden) void refresh();
    };
    const stop = watch(scope, reload, { flush: "sync", immediate: true });
    const timer = window.setInterval(recheck, 30000);
    window.addEventListener("focus", recheck);
    window.addEventListener("pageshow", recheck);
    window.addEventListener("pagehide", clear);
    window.addEventListener("pengolo-access-invalidated", reload);
    document.addEventListener("visibilitychange", recheck);
    nuxt.vueApp.onUnmount(() => {
      stop();
      clear();
      window.clearInterval(timer);
      window.removeEventListener("focus", recheck);
      window.removeEventListener("pageshow", recheck);
      window.removeEventListener("pagehide", clear);
      window.removeEventListener("pengolo-access-invalidated", reload);
      document.removeEventListener("visibilitychange", recheck);
    });
  }
  return { provide: { extensionUi: { entries, releases, refresh, clear } } };
});

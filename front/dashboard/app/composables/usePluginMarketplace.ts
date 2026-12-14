import { record } from "../../shared/records.ts";
import {
  parsePendingPluginArchives,
  type PluginArchiveReceipt,
} from "~/utils/plugin-archive";
import {
  parsePluginMarketplace,
  validInstallationParameters,
  type InstallationParameters,
  type MarketplaceRelease,
} from "~/utils/marketplace";

const browse =
  "query StudioMarketplace { pluginMarketplace canImportPlugin pendingPluginArchives }";
const activation =
  "mutation StudioPluginActivation($input:ExecutableCapabilityActivationInput!){administration{setExecutableCapabilityActivation(input:$input){state activationRevision}}}";

export type MarketplaceMutation =
  "changed" | "stale" | "failed" | "invalidated";

/** Reads approved metadata without opening plugin views or invoking their operations. */
export const usePluginMarketplace = () => {
  const { session } = useAccount();
  const extensions = useNuxtApp().$extensionUi;
  const scope = computed(() => {
    const current = session.value;
    return current && !current.requiresPasskey
      ? JSON.stringify([current.tenant, current.subject])
      : "";
  });
  const releases = shallowRef<readonly MarketplaceRelease[]>([]);
  const status = ref<"loading" | "ready" | "unavailable">("loading");
  const pending = ref(false);
  const canImport = ref(false);
  const pendingArchives = shallowRef<readonly PluginArchiveReceipt[]>([]);
  let discovery: AbortController | undefined;
  let mutation: AbortController | undefined;
  let visible = false;
  let recheck: number | undefined;

  const clear = () => {
    discovery?.abort();
    mutation?.abort();
    discovery = undefined;
    mutation = undefined;
    releases.value = [];
    canImport.value = false;
    pendingArchives.value = [];
    status.value = "loading";
    pending.value = false;
  };

  const refresh = async () => {
    if (!visible || !scope.value || discovery || mutation) return;
    if (status.value === "unavailable") status.value = "loading";
    const controller = new AbortController();
    discovery = controller;
    const startingScope = scope.value;
    const current = () =>
      !controller.signal.aborted && visible && startingScope === scope.value;
    try {
      const result = await $fetch<unknown>("/graphql", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        retry: 0,
        timeout: 8000,
        signal: controller.signal,
        body: { query: browse },
      });
      const envelope = record(result);
      const data = record(envelope.data);
      if (
        (Array.isArray(envelope.errors) && envelope.errors.length > 0) ||
        !Object.hasOwn(data, "pluginMarketplace")
      )
        throw new Error("Marketplace unavailable");
      const next = await parsePluginMarketplace(data.pluginMarketplace);
      if (!current()) return;
      releases.value = next;
      canImport.value = data.canImportPlugin === true;
      pendingArchives.value = canImport.value
        ? parsePendingPluginArchives(data.pendingPluginArchives)
        : [];
      status.value = "ready";
    } catch {
      if (!current()) return;
      releases.value = [];
      canImport.value = false;
      pendingArchives.value = [];
      status.value = "unavailable";
    } finally {
      if (discovery === controller) discovery = undefined;
    }
  };

  const refreshAfterImport = () => {
    discovery?.abort();
    discovery = undefined;
    void refresh();
  };

  const reset = () => {
    clear();
    void refresh();
  };
  const reactivate = () => {
    visible = true;
    void refresh();
  };
  const suspend = () => {
    visible = false;
    clear();
  };
  const checkVisible = () => {
    if (document.visibilityState === "visible") void refresh();
  };

  watch(scope, reset, { flush: "sync" });
  onMounted(() => {
    reactivate();
    recheck = window.setInterval(checkVisible, 30000);
    window.addEventListener("focus", checkVisible);
    window.addEventListener("pageshow", checkVisible);
    window.addEventListener("pagehide", clear);
    document.addEventListener("visibilitychange", checkVisible);
    window.addEventListener("pengolo-access-invalidated", reset);
  });
  onActivated(reactivate);
  onDeactivated(suspend);
  onBeforeUnmount(() => {
    suspend();
    window.clearInterval(recheck);
    window.removeEventListener("focus", checkVisible);
    window.removeEventListener("pageshow", checkVisible);
    window.removeEventListener("pagehide", clear);
    document.removeEventListener("visibilitychange", checkVisible);
    window.removeEventListener("pengolo-access-invalidated", reset);
  });

  /** Confirm the reviewed exact version and activation revision with Gateway. */
  const setActive = async (
    approved: MarketplaceRelease,
    enable: boolean,
    parameters?: InstallationParameters,
    replacing?: MarketplaceRelease,
    resume = false,
  ): Promise<MarketplaceMutation> => {
    if (!visible || !scope.value || mutation) return "invalidated";
    const latest = releases.value.find(
      ({ capabilityId, version }) =>
        capabilityId === approved.capabilityId && version === approved.version,
    );
    if (
      !latest?.canManage ||
      latest.state === "unapproved" ||
      latest.state !== approved.state ||
      latest.revision !== approved.revision ||
      latest.installationId !== approved.installationId ||
      latest.installationVersion !== approved.installationVersion ||
      (resume &&
        (!enable ||
          replacing ||
          latest.state !== "disabled" ||
          !latest.installationId ||
          !latest.revision)) ||
      JSON.stringify(latest.marketplace) !==
        JSON.stringify(approved.marketplace) ||
      latest.releaseSha256 !== approved.releaseSha256 ||
      (enable === (latest.state === "active") && !parameters) ||
      (enable && !!latest.marketplace.installation && !latest.releaseSha256) ||
      (parameters &&
        (!enable ||
          !validInstallationParameters(latest.marketplace, parameters))) ||
      (replacing &&
        (!enable ||
          replacing.capabilityId !== latest.capabilityId ||
          replacing.version === latest.version ||
          !replacing.revision ||
          !releases.value.some(
            (entry) =>
              entry.capabilityId === replacing.capabilityId &&
              entry.version === replacing.version &&
              entry.canManage &&
              entry.state === "active" &&
              entry.revision === replacing.revision,
          )))
    )
      return "stale";

    discovery?.abort();
    discovery = undefined;
    const controller = new AbortController();
    mutation = controller;
    pending.value = true;
    const startingScope = scope.value;
    const current = () =>
      !controller.signal.aborted && visible && startingScope === scope.value;
    const state = enable ? "ACTIVE" : "REVOKED";
    try {
      const result = await $fetch<unknown>("/graphql", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        retry: 0,
        timeout: 12000,
        signal: controller.signal,
        body: {
          query: activation,
          variables: {
            input: {
              capabilityId: latest.capabilityId,
              capabilityVersion: latest.version,
              state,
              ...(resume ? { resumeInstallation: true } : {}),
              ...(latest.releaseSha256
                ? { expectedReleaseSha256: latest.releaseSha256 }
                : {}),
              ...(parameters && latest.marketplace.installation
                ? { installationJson: JSON.stringify(parameters) }
                : {}),
              ...(replacing
                ? {
                    replacesVersion: replacing.version,
                    replacesRevision: replacing.revision,
                  }
                : {}),
              ...(latest.revision
                ? { expectedActivationRevision: latest.revision }
                : {}),
            },
          },
        },
      });
      if (!current()) return "invalidated";
      const envelope = record(result);
      const errors = Array.isArray(envelope.errors) ? envelope.errors : [];
      if (errors.length)
        return errors.some(
          (entry: unknown) =>
            record(record(entry).extensions).code === "CONFLICT",
        )
          ? "stale"
          : "failed";
      const receipt = record(
        record(record(envelope.data).administration)
          .setExecutableCapabilityActivation,
      );
      const revision = receipt.activationRevision;
      if (
        receipt.state !== state ||
        typeof revision !== "string" ||
        !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(revision)
      )
        return "failed";
      // A replacement retires the previous revision atomically. Its new
      // revision is known only after the authoritative catalogue refresh.
      releases.value = releases.value
        .filter(
          (entry) =>
            !replacing ||
            entry.capabilityId !== replacing.capabilityId ||
            entry.version !== replacing.version,
        )
        .map((entry) =>
          entry === latest
            ? {
                ...entry,
                state: enable ? "active" : "disabled",
                revision,
                ...(parameters && latest.marketplace.installation
                  ? { parameters }
                  : {}),
              }
            : entry,
        );
      extensions.clear();
      void extensions.refresh();
      return "changed";
    } catch {
      return current() ? "failed" : "invalidated";
    } finally {
      if (mutation === controller) {
        mutation = undefined;
        pending.value = false;
        void refresh();
      }
    }
  };

  return {
    releases,
    scope,
    status,
    pending,
    refresh,
    setActive,
    canImport,
    pendingArchives,
    refreshAfterImport,
  };
};

<script setup lang="ts">
import type {
  InstallationParameters,
  MarketplaceRelease,
} from "~/utils/marketplace";

const router = useRouter();
const route = useRoute();
const { t } = useI18n();
const extensions = useNuxtApp().$extensionUi;
const {
  releases,
  scope,
  status,
  pending,
  refresh,
  setActive,
  canImport,
  pendingArchives,
  refreshAfterImport,
} = usePluginMarketplace();
const root = ref<HTMLElement>();
const reviewed = shallowRef<MarketplaceRelease>();
interface Review {
  target: MarketplaceRelease;
  replacing?: MarketplaceRelease;
  editing: boolean;
  initial: InstallationParameters;
}
const preparation = shallowRef<Review>();
const drafts = shallowReactive(new Map<string, Review>());
const draftKey = (release: MarketplaceRelease) =>
  JSON.stringify([release.capabilityId, release.version]);
const notice = ref<
  "saved" | "updated" | "activated" | "deactivated" | "stale" | "failed"
>();
const installations = computed(() => route.query.view === "installations");
const requestedId = computed(() =>
  typeof route.query.plugin === "string" ? route.query.plugin : "",
);
const requestedVersion = computed(() =>
  typeof route.query.version === "string" ? route.query.version : "",
);
const versions = computed(() =>
  releases.value
    .filter((entry) => entry.capabilityId === requestedId.value)
    .toSorted((left, right) =>
      right.version.localeCompare(left.version, undefined, { numeric: true }),
    ),
);
const selected = computed(() =>
  requestedVersion.value
    ? versions.value.find((entry) => entry.version === requestedVersion.value)
    : (versions.value.find(({ state }) => state === "active") ??
      versions.value[0]),
);
const requestedConfiguration = computed(() =>
  typeof route.query.configure === "string" ? route.query.configure : "",
);
const configuring = computed(() => requestedConfiguration.value !== "");
const settings = computed(() => {
  const product = selected.value;
  if (product?.state !== "active" || !product.revision) return [];
  return extensions.entries.value.filter(
    ({ release, entry }) =>
      release.capabilityId === product.capabilityId &&
      release.version === product.version &&
      release.revision === product.revision &&
      entry.kind === "settings",
  );
});
const settingsRoute = (product: MarketplaceRelease, entryId: string) => ({
  path: "/marketplace",
  query: {
    view: "installations",
    plugin: product.capabilityId,
    version: product.version,
    configure: entryId,
  },
});
const configurationRoute = computed(() => {
  const product = selected.value;
  const first = settings.value[0];
  return product && first ? settingsRoute(product, first.entry.id) : undefined;
});
const configuration = computed(() => {
  const product = selected.value;
  if (
    !installations.value ||
    !requestedVersion.value ||
    !product ||
    requestedVersion.value !== product.version
  )
    return;
  return settings.value.find(
    ({ entry }) => entry.id === requestedConfiguration.value,
  );
});
const overview = (installed: boolean) => ({
  path: "/marketplace",
  query: installed ? { view: "installations" } : {},
});
const catalogTabs = computed(() => [
  { value: "browse", label: t("marketplace.browse") },
  { value: "installations", label: t("marketplace.installations") },
]);
const catalogTab = computed({
  get: () => (installations.value ? "installations" : "browse"),
  set: (value: string) => {
    void router.push(overview(value === "installations"));
  },
});
const version = (version: string) => {
  void router.replace({ query: { ...route.query, version } });
};
const replacingRelease = (target: MarketplaceRelease) =>
  target.state === "active"
    ? undefined
    : releases.value.find(
        (row) =>
          row.capabilityId === target.capabilityId &&
          row.version !== target.version &&
          row.state === "active",
      );
const review = (target: MarketplaceRelease, editing = false) => {
  if (!target.canManage || target.state === "unapproved" || pending.value)
    return;
  const replacing = replacingRelease(target);
  const draft = drafts.get(draftKey(target));
  const initial = draft?.initial ?? target.parameters ?? {};
  preparation.value = { target, editing, replacing, initial };
  reviewed.value = target;
  notice.value = undefined;
};
const detailed = computed(() => {
  const request = preparation.value;
  return request &&
    (request.editing ||
      request.replacing ||
      (request.target.state !== "active" &&
        request.target.marketplace.installation))
    ? request
    : undefined;
});
const clearReview = () => {
  reviewed.value = undefined;
  preparation.value = undefined;
  notice.value = undefined;
};
const reset = () => {
  clearReview();
  drafts.clear();
};
const saveDraft = (initial: InstallationParameters) => {
  const current = detailed.value;
  if (!current || pending.value) return;
  drafts.set(draftKey(current.target), { ...current, initial: { ...initial } });
  clearReview();
  notice.value = "saved";
};
const confirm = async (
  parameters: InstallationParameters | undefined,
  resume: boolean,
) => {
  const request = preparation.value;
  if (!request || pending.value) return;
  const { target, editing, replacing } = request;
  const enable = editing || target.state !== "active";
  const result = await setActive(target, enable, parameters, replacing, resume);
  if (result === "invalidated" || request !== preparation.value) return;
  clearReview();
  if (result !== "failed") drafts.delete(draftKey(target));
  notice.value =
    result !== "changed"
      ? result
      : editing || replacing
        ? "updated"
        : enable
          ? "activated"
          : "deactivated";
};

watch(
  scope,
  (current, previous) => {
    reset();
    if (previous && current !== previous && route.path === "/marketplace")
      void router.replace(overview(false));
  },
  { flush: "sync" },
);
watch(() => route.fullPath, clearReview);

const currentReview = ({ target, replacing }: Review) =>
  releases.value.some(
    (row) =>
      row.capabilityId === target.capabilityId &&
      row.version === target.version &&
      row.revision === target.revision &&
      row.installationId === target.installationId &&
      row.installationVersion === target.installationVersion &&
      row.canManage &&
      row.state === target.state &&
      row.releaseSha256 === target.releaseSha256 &&
      JSON.stringify(row.marketplace) === JSON.stringify(target.marketplace),
  ) && replacingRelease(target)?.revision === replacing?.revision;
watch(
  releases,
  () => {
    for (const [key, draft] of drafts) {
      if (!currentReview(draft)) drafts.delete(key);
    }
    if (
      preparation.value &&
      !pending.value &&
      !currentReview(preparation.value)
    ) {
      clearReview();
      notice.value = "stale";
    }
  },
  { flush: "sync" },
);
watch(
  () => configuration.value?.key ?? selected.value?.capabilityId,
  async (id, previous) => {
    if (id === previous) return;
    await nextTick();
    root.value
      ?.querySelector<HTMLHeadingElement>("h1")
      ?.focus({ preventScroll: true });
    root.value?.closest("main")?.scrollTo({ top: 0 });
  },
);
onDeactivated(reset);
onBeforeUnmount(reset);
useHead(() => ({
  title: selected.value
    ? `${selected.value.marketplace.name} · ${t("marketplace.title")}`
    : t("marketplace.title"),
  meta: [{ name: "referrer", content: "no-referrer" }],
}));
</script>

<template>
  <div ref="root" class="studio-extension-surface marketplace-surface">
    <div class="marketplace-workspace">
      <div v-if="notice" class="marketplace-notice">
        <UiAlert
          :tone="
            notice === 'stale' || notice === 'failed' ? 'danger' : 'success'
          "
        >
          {{ $t(`marketplace.feedback.${notice}`) }}
        </UiAlert>
      </div>
      <template v-if="configuring">
        <header class="marketplace-header marketplace-header--product">
          <NuxtLink
            :to="overview(true)"
            :prefetch="false"
            class="cds--link marketplace-back"
          >
            <span
              class="marketplace-icon marketplace-icon--back"
              aria-hidden="true"
            />
            {{ $t("marketplace.backToInstalled") }}
          </NuxtLink>
          <h1 tabindex="-1" class="ui-heading-page">
            {{ selected?.marketplace.name ?? $t("marketplace.configuration") }}
          </h1>
          <nav
            v-if="selected && settings.length > 1"
            class="marketplace-configuration-nav"
            :aria-label="$t('marketplace.configuration')"
          >
            <NuxtLink
              v-for="{ entry, key } in settings"
              :key="key"
              :to="settingsRoute(selected, entry.id)"
              :prefetch="false"
              :aria-current="
                configuration?.entry === entry ? 'page' : undefined
              "
              class="cds--link"
              >{{ entry.title }}</NuxtLink
            >
          </nav>
        </header>
        <div v-if="configuration" class="marketplace-configuration">
          <ExtensionHost
            :key="configuration.key"
            :release="configuration.release"
            :entry="configuration.entry"
          />
        </div>
      </template>
      <MarketplaceProduct
        v-else-if="selected"
        :release="selected"
        :versions="versions"
        :releases="releases"
        :draft="drafts.has(draftKey(selected))"
        :configuration-route="configurationRoute"
        @edit="review($event, true)"
        @version="version"
        @review="review"
      />
      <header v-else class="marketplace-header">
        <div class="marketplace-product-head">
          <div class="marketplace-product-head__title">
            <h1 tabindex="-1" class="ui-heading-page">
              {{ $t("marketplace.title") }}
            </h1>
            <p class="marketplace-header__description">
              {{ $t("marketplace.description") }}
            </p>
          </div>
          <MarketplaceImport
            v-if="canImport"
            :key="scope"
            @submitted="refreshAfterImport"
          />
        </div>
        <UiTabs
          v-model="catalogTab"
          class="marketplace-navigation"
          :label="$t('marketplace.title')"
          :options="catalogTabs"
        />
      </header>
      <div
        v-if="status === 'loading'"
        class="marketplace-response marketplace-response--loading"
        role="status"
      >
        <UiSpinner class="marketplace-spinner" />
        {{ $t("marketplace.loading") }}
      </div>
      <div v-else-if="status === 'unavailable'" class="marketplace-response">
        <UiAlert tone="danger">{{ $t("marketplace.unavailable") }}</UiAlert>
        <UiButton variant="secondary" :action="refresh">{{
          $t("marketplace.retry")
        }}</UiButton>
      </div>
      <div
        v-else-if="
          (requestedId && !selected) || (configuring && !configuration)
        "
        class="marketplace-response"
      >
        <UiAlert tone="warning">{{
          $t("marketplace.releaseUnavailable")
        }}</UiAlert>
      </div>
      <MarketplaceCatalog
        v-if="status === 'ready' && !requestedId && !configuring"
        :key="scope"
        :releases="releases"
        :installations="installations"
        :pending-archives="pendingArchives"
      />
      <MarketplaceInstallation
        v-if="detailed"
        :release="detailed.target"
        :initial="detailed.initial"
        :replacing="detailed.replacing"
        :editing="detailed.editing"
        :releases="releases"
        :pending="pending"
        @save="saveDraft"
        @close="clearReview"
        @confirm="confirm"
      />
      <MarketplaceConfirmation
        v-else-if="reviewed"
        :release="reviewed"
        :pending="pending"
        @close="clearReview"
        @confirm="confirm"
      />
    </div>
  </div>
</template>

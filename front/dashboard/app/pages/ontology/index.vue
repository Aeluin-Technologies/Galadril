<script setup lang="ts">
import {
  CircleStackIcon,
  PlusIcon,
  XMarkIcon,
} from "@heroicons/vue/24/outline";
import type { GolOntologyPackage, GolSummary } from "~/types/ontology";
const api = useOntologyCatalog(),
  { session } = useAccount();
const items = shallowRef<GolSummary[]>([]),
  packages = shallowRef<GolOntologyPackage[]>([]),
  search = ref("");
const busy = ref(false),
  failed = ref(false),
  packagesFailed = ref(false),
  installFailed = ref(false),
  canCreate = ref(false);
const searchInput = ref<HTMLInputElement | null>(null);
let epoch = 0;
const filtered = computed(() =>
  items.value.filter((item) =>
    `${item.displayName} ${item.ontologyId}`
      .toLocaleLowerCase()
      .includes(search.value.trim().toLocaleLowerCase()),
  ),
);
const available = computed(() => {
  const installed = new Map(items.value.map((item) => [item.ontologyId, item]));
  const term = search.value.trim().toLocaleLowerCase();
  return packages.value.flatMap<
    GolOntologyPackage & { expectedRevision?: string }
  >((item) => {
    if (
      !`${item.displayName} ${item.ontologyId} ${item.pluginId}`
        .toLocaleLowerCase()
        .includes(term)
    )
      return [];
    const current = installed.get(item.ontologyId);
    if (!current) return [{ ...item, expectedRevision: undefined }];
    if (
      current.origin?.pluginId === item.pluginId &&
      (current.origin.pluginVersion !== item.pluginVersion ||
        current.origin.packageVersion !== item.packageVersion)
    )
      return [{ ...item, expectedRevision: current.sourceRevision }];
    return [];
  });
});
const hasPackagesPanel = computed(
  () =>
    packagesFailed.value ||
    installFailed.value ||
    (available.value.length > 0 && !failed.value),
);
const filteredEmpty = computed(
  () => search.value.trim().length > 0 && items.value.length > 0,
);
const clearSearch = () => {
  search.value = "";
  searchInput.value?.focus();
};
function clear() {
  epoch++;
  api.cancel();
  items.value = [];
  packages.value = [];
  packagesFailed.value = false;
  installFailed.value = false;
  canCreate.value = false;
  busy.value = false;
}
async function load() {
  const request = ++epoch;
  busy.value = true;
  failed.value = false;
  packagesFailed.value = false;
  try {
    const [installed, allowed, inventory] = await Promise.all([
      api.browse().catch(() => null),
      api.canManage().catch(() => false),
      api.packages().catch(() => null),
    ]);
    if (request !== epoch) return;
    if (installed) items.value = installed;
    failed.value = installed === null;
    packages.value = inventory ?? [];
    packagesFailed.value = allowed && inventory === null;
    canCreate.value = allowed;
  } finally {
    if (request === epoch) busy.value = false;
  }
}
async function install(item: GolOntologyPackage, expectedRevision?: string) {
  const request = epoch;
  installFailed.value = false;
  try {
    const installed = await api.install(item, expectedRevision);
    if (request !== epoch) return;
    items.value = [
      ...items.value.filter(
        (value) => value.ontologyId !== installed.ontologyId,
      ),
      installed,
    ];
    await load();
  } catch {
    if (request === epoch) installFailed.value = true;
  }
}
const invalidate = () => {
  clear();
  void load();
};
onActivated(() => {
  void load();
});
onDeactivated(clear);
onBeforeUnmount(clear);
watch(
  () => JSON.stringify([session.value?.tenant, session.value?.subject]),
  invalidate,
);
onMounted(() =>
  window.addEventListener("pengolo-access-invalidated", invalidate),
);
onBeforeUnmount(() =>
  window.removeEventListener("pengolo-access-invalidated", invalidate),
);
</script>
<template>
  <section
    class="registry-catalog flex h-full min-h-0 flex-col overflow-hidden bg-canvas"
  >
    <header
      class="registry-catalog__gutter shrink-0 border-b border-layer-border bg-layer py-6"
    >
      <UiPageHeader
        :title="$t('gol.catalog')"
        :description="$t('gol.catalogHelp')"
      >
        <template #actions>
          <NuxtLink
            v-if="canCreate"
            to="/ontology/new"
            class="cds--btn cds--btn--primary"
          >
            {{ $t("gol.newOntology") }}
            <PlusIcon class="cds--btn__icon" aria-hidden="true" />
          </NuxtLink>
        </template>
      </UiPageHeader>
    </header>
    <div class="min-h-0 flex-1 overflow-auto">
      <div
        class="registry-catalog__gutter cds--css-grid cds--css-grid--full-width items-start py-6"
      >
        <div
          class="registry-toolbar cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-16 bg-layer"
          role="search"
          :aria-label="$t('gol.catalog')"
        >
          <p class="registry-toolbar__count text-sm text-muted" role="status">
            <template v-if="!busy && !failed">
              {{ $t("gol.resultCount", filtered.length) }}
            </template>
          </p>
          <div class="registry-toolbar__search cds--layer-two">
            <div class="cds--search cds--layout--size-md">
              <label for="gol-catalog-search" class="cds--label">
                {{ $t("gol.search") }}
              </label>
              <span
                class="cds--search-magnifier-icon ui-search-icon text-primary-foreground"
                aria-hidden="true"
              />
              <input
                id="gol-catalog-search"
                ref="searchInput"
                v-model="search"
                class="cds--search-input"
                type="text"
                :placeholder="$t('gol.search')"
                autocomplete="off"
              />
              <button
                v-if="search"
                type="button"
                class="cds--search-close"
                :aria-label="$t('gol.clearSearch')"
                @click="clearSearch"
              >
                <XMarkIcon class="size-4" aria-hidden="true" />
              </button>
            </div>
          </div>
        </div>
        <div
          class="cds--sm:col-span-4 cds--md:col-span-8 min-w-0 space-y-4"
          :class="
            hasPackagesPanel ? 'cds--lg:col-span-10' : 'cds--lg:col-span-16'
          "
        >
          <p v-if="busy" role="status" class="text-sm text-muted">
            {{ $t("gol.loading") }}
          </p>
          <UiAlert v-if="failed" tone="danger"
            >{{ $t("gol.unavailable")
            }}<UiButton variant="ghost" :action="load">{{
              $t("gol.retry")
            }}</UiButton></UiAlert
          >
          <ul
            v-if="filtered.length"
            class="divide-y divide-layer-border bg-layer"
          >
            <li
              v-for="item in filtered"
              :key="item.ontologyId"
              class="flex flex-wrap items-center justify-between gap-4 p-4"
            >
              <div class="flex min-w-0 items-start gap-3">
                <CircleStackIcon
                  class="size-5 shrink-0 text-primary-foreground"
                  aria-hidden="true"
                />
                <div class="min-w-0 [overflow-wrap:anywhere]">
                  <NuxtLink
                    :to="`/ontology/edit/${encodeURIComponent(item.ontologyId)}`"
                    class="cds--link font-medium"
                    >{{ item.displayName }}</NuxtLink
                  >
                  <p class="mt-1 text-xs text-muted">{{ item.ontologyId }}</p>
                  <p v-if="item.origin" class="mt-1 text-xs text-muted">
                    {{
                      $t("gol.packageOrigin", {
                        plugin: item.origin.pluginId,
                        version: item.origin.packageVersion,
                      })
                    }}
                  </p>
                </div>
              </div>
              <UiBadge
                variant="status"
                :tone="item.activeGeneration ? 'success' : 'neutral'"
                >{{
                  $t(
                    item.activeGeneration
                      ? "gol.publishedState"
                      : "gol.draftState",
                  )
                }}</UiBadge
              >
            </li>
          </ul>
          <UiEmptyState
            v-else-if="!busy && !failed"
            :title="$t(filteredEmpty ? 'gol.filteredEmpty' : 'gol.empty')"
            :description="
              $t(filteredEmpty ? 'gol.filteredEmptyHelp' : 'gol.emptyHelp')
            "
            class="bg-layer px-4"
          >
            <template #illustration><OntologyCatalogIllustration /></template>
            <UiButton
              v-if="filteredEmpty"
              variant="secondary"
              @click="clearSearch"
            >
              {{ $t("gol.clearFilters") }}
            </UiButton>
            <a
              v-else
              href="https://github.com/Aeluin-Technologies/Galadril/blob/main/docs/src/architecture/gol-registry.md"
              class="cds--link registry-doc-link"
            >
              {{ $t("gol.documentation") }}
              <span class="registry-doc-link__icon" aria-hidden="true" />
            </a>
          </UiEmptyState>
        </div>
        <aside
          v-if="hasPackagesPanel"
          class="registry-catalog__packages cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-6 min-w-0 space-y-4"
          :aria-label="$t('gol.availablePackages')"
        >
          <UiAlert v-if="packagesFailed" tone="danger">
            {{ $t("gol.packagesUnavailable") }}
            <UiButton variant="ghost" :action="load">{{
              $t("gol.retry")
            }}</UiButton>
          </UiAlert>
          <UiAlert v-if="installFailed" tone="danger">
            {{ $t("gol.packageInstallFailed") }}
          </UiAlert>
          <section
            v-if="available.length && !failed"
            aria-labelledby="gol-packages-heading"
            class="bg-layer"
          >
            <h2
              id="gol-packages-heading"
              class="ui-heading-section border-b border-layer-border px-4 py-4"
            >
              {{ $t("gol.availablePackages") }}
            </h2>
            <ul class="divide-y divide-layer-border bg-layer">
              <li
                v-for="item in available"
                :key="item.ontologyId"
                class="flex flex-wrap items-center justify-between gap-4 p-4"
              >
                <div>
                  <p class="font-medium">{{ item.displayName }}</p>
                  <p class="mt-1 text-xs text-muted">
                    {{
                      $t("gol.packageOrigin", {
                        plugin: item.pluginId,
                        version: item.packageVersion,
                      })
                    }}
                  </p>
                  <p
                    v-if="item.requiredPlugins.length"
                    class="mt-1 text-xs text-muted"
                  >
                    {{
                      $t("gol.packageRequires", {
                        plugins: item.requiredPlugins
                          .map(
                            ({ pluginId, pluginVersion }) =>
                              `${pluginId} ${pluginVersion}`,
                          )
                          .join(", "),
                      })
                    }}
                  </p>
                </div>
                <UiButton
                  variant="secondary"
                  :aria-label="
                    $t(
                      item.expectedRevision
                        ? 'gol.updateNamedPackage'
                        : 'gol.installNamedPackage',
                      { name: item.displayName },
                    )
                  "
                  :action="() => install(item, item.expectedRevision)"
                >
                  {{
                    $t(
                      item.expectedRevision
                        ? "gol.updateDraft"
                        : "gol.installDraft",
                    )
                  }}
                </UiButton>
              </li>
            </ul>
          </section>
        </aside>
      </div>
    </div>
  </section>
</template>

<style scoped>
.registry-catalog {
  --registry-gutter: var(--ui-space-05);
}

.registry-catalog__gutter {
  padding-inline: var(--registry-gutter);
}

.registry-toolbar {
  display: grid;
  align-items: center;
  gap: var(--ui-space-03);
  padding: var(--ui-space-03) var(--ui-space-05);
  border-block-end: 1px solid var(--cds-border-subtle-01);
}

.registry-toolbar__count {
  min-block-size: 1.25rem;
}

.registry-toolbar__search {
  min-inline-size: 0;
}

.registry-catalog__packages {
  margin-block-start: var(--ui-space-05);
}

@media (min-width: 42rem) {
  .registry-catalog {
    --registry-gutter: var(--ui-space-06);
  }

  .registry-toolbar {
    grid-template-columns: minmax(0, 1fr) min(42%, 32rem);
  }
}

@media (min-width: 66rem) {
  .registry-catalog {
    --registry-gutter: var(--ui-space-07);
  }

  .registry-catalog__packages {
    margin-block-start: 0;
  }
}

.registry-doc-link {
  display: inline-flex;
  align-items: center;
  gap: var(--ui-space-03);
}

.registry-doc-link__icon {
  flex: none;
  inline-size: 1rem;
  block-size: 1rem;
  background: currentColor;
  mask: var(--ui-launch-icon) center / contain no-repeat;
}
</style>

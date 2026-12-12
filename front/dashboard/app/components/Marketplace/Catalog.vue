<script setup lang="ts">
import type { MarketplaceRelease } from "~/utils/marketplace";
import type { PluginArchiveReceipt } from "~/utils/plugin-archive";

const props = defineProps<{
  releases: readonly MarketplaceRelease[];
  installations: boolean;
  pendingArchives: readonly PluginArchiveReceipt[];
}>();
const search = ref("");
const origin = ref("all");
const category = ref("");
const view = ref<"grid" | "list">("grid");
const { t, locale } = useI18n();
const sort = ref("ascending");
const sortOptions = computed(() => [
  { value: "ascending", label: t("marketplace.ascending") },
  { value: "descending", label: t("marketplace.descending") },
  { value: "publisher", label: t("marketplace.byPublisher") },
  { value: "category", label: t("marketplace.byCategory") },
]);
const collator = computed(
  () =>
    new Intl.Collator(locale.value, {
      numeric: true,
      sensitivity: "base",
    }),
);
function compareReleases(left: MarketplaceRelease, right: MarketplaceRelease) {
  const { compare } = collator.value;
  const a = left.marketplace;
  const b = right.marketplace;
  const byName = compare(a.name, b.name);
  const primary =
    sort.value === "publisher"
      ? compare(a.publisher, b.publisher)
      : sort.value === "category"
        ? compare(a.category ?? "", b.category ?? "")
        : sort.value === "descending"
          ? -byName
          : byName;
  return (
    primary ||
    byName ||
    compare(left.capabilityId, right.capabilityId) ||
    compare(right.version, left.version)
  );
}
const originOptions = computed(() => [
  { value: "all", label: t("marketplace.allOrigins") },
  { value: "official", label: t("marketplace.origin.official") },
  { value: "third_party", label: t("marketplace.origin.third_party") },
  { value: "community", label: t("marketplace.origin.community") },
]);
const byIdentity = computed(() => {
  const versions = new Map<string, MarketplaceRelease>();
  const candidates = props.releases.toSorted((left, right) =>
    right.version.localeCompare(left.version, undefined, { numeric: true }),
  );
  const installed = new Set(
    candidates
      .filter(({ state }) => state === "active" || state === "disabled")
      .map(({ capabilityId }) => capabilityId),
  );
  for (const candidate of candidates) {
    if (props.installations) {
      if (candidate.state === "active" || candidate.state === "disabled")
        versions.set(
          `${candidate.capabilityId}@${candidate.version}`,
          candidate,
        );
    } else if (
      !installed.has(candidate.capabilityId) &&
      !versions.has(candidate.capabilityId)
    ) {
      versions.set(candidate.capabilityId, candidate);
    }
  }
  return [...versions.values()];
});
const categories = computed(() => {
  const names = new Map<string, number>();
  for (const release of byIdentity.value) {
    const name = release.marketplace.category;
    if (name) names.set(name, (names.get(name) ?? 0) + 1);
  }
  return [...names].sort(([left], [right]) => left.localeCompare(right));
});
const matching = computed(() => {
  const words = search.value
    .trim()
    .slice(0, 256)
    .toLocaleLowerCase()
    .split(/\s+/);
  return byIdentity.value
    .filter(
      ({ marketplace, capabilityId }) =>
        (!category.value || marketplace.category === category.value) &&
        (origin.value === "all" || marketplace.origin === origin.value) &&
        words.every((word) =>
          [
            marketplace.name,
            marketplace.publisher,
            marketplace.description,
            capabilityId,
          ].some((value) => value.toLocaleLowerCase().includes(word)),
        ),
    )
    .sort(compareReleases);
});

watch(
  () => props.installations,
  () => {
    search.value = "";
    origin.value = "all";
    category.value = "";
  },
);
watch(categories, (next) => {
  if (!next.some(([name]) => name === category.value)) category.value = "";
});
</script>

<template>
  <div class="cds--css-grid cds--css-grid--full-width marketplace-catalog">
    <aside
      class="cds--sm:col-span-4 cds--md:col-span-2 cds--lg:col-span-3 marketplace-catalog__filters"
    >
      <h2 class="marketplace-label">
        {{ $t("marketplace.categories") }}
      </h2>
      <div
        class="marketplace-filter-list"
        :aria-label="$t('marketplace.categories')"
        role="group"
      >
        <UiButton
          variant="ghost"
          size="sm"
          align="start"
          :aria-pressed="!category"
          @click="category = ''"
          >{{ $t("marketplace.allCategories") }}</UiButton
        >
        <UiButton
          v-for="[name, count] in categories"
          :key="name"
          variant="ghost"
          size="sm"
          align="start"
          :aria-pressed="category === name"
          @click="category = name"
        >
          <span class="marketplace-filter-label">{{ name }} ({{ count }})</span>
        </UiButton>
      </div>
    </aside>
    <section
      class="cds--sm:col-span-4 cds--md:col-span-6 cds--lg:col-span-13 marketplace-catalog__results"
      :aria-label="$t('marketplace.results')"
    >
      <div class="marketplace-toolbar">
        <UiSearch
          v-model="search"
          :label="$t('marketplace.search')"
          :placeholder="$t('marketplace.search')"
        />
        <UiSelect
          v-model="origin"
          :label="$t('marketplace.filterOrigin')"
          :options="originOptions"
        />
        <UiSelect
          v-model="sort"
          :label="$t('marketplace.sortBy')"
          :options="sortOptions"
        />
      </div>
      <div class="marketplace-results-heading">
        <p class="marketplace-secondary" role="status">
          {{ $t("marketplace.resultCount", matching.length) }}
        </p>
        <div
          class="marketplace-view-controls"
          role="group"
          :aria-label="$t('marketplace.display')"
        >
          <UiButton
            :aria-label="$t('marketplace.gridView')"
            icon-only
            variant="ghost"
            size="sm"
            :aria-pressed="view === 'grid'"
            @click="view = 'grid'"
            ><span
              class="marketplace-icon marketplace-icon--grid"
              aria-hidden="true"
          /></UiButton>
          <UiButton
            :aria-label="$t('marketplace.listView')"
            icon-only
            variant="ghost"
            size="sm"
            :aria-pressed="view === 'list'"
            @click="view = 'list'"
            ><span
              class="marketplace-icon marketplace-icon--list"
              aria-hidden="true"
          /></UiButton>
        </div>
      </div>
      <UiEmptyState
        v-if="!matching.length"
        :title="
          $t(
            installations
              ? 'marketplace.noInstallations'
              : 'marketplace.noResults',
          )
        "
        :description="$t('marketplace.emptyDescription')"
      />
      <div v-else-if="view === 'grid'" class="marketplace-card-grid">
        <MarketplaceProductCard
          v-for="release in matching"
          :key="`${release.capabilityId}@${release.version}`"
          :release="release"
          :installations="installations"
        />
      </div>
      <div v-else class="marketplace-table-scroll">
        <UiTable>
          <caption class="cds--visually-hidden">
            {{
              $t("marketplace.results")
            }}
          </caption>
          <thead>
            <tr>
              <th scope="col">{{ $t("marketplace.plugin") }}</th>
              <th scope="col">{{ $t("marketplace.publisher") }}</th>
              <th scope="col">{{ $t("marketplace.version") }}</th>
              <th scope="col">{{ $t("marketplace.status") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="release in matching"
              :key="`${release.capabilityId}@${release.version}`"
            >
              <td class="marketplace-table__name">
                <NuxtLink
                  :to="{
                    path: '/marketplace',
                    query: {
                      ...(installations ? { view: 'installations' } : {}),
                      plugin: release.capabilityId,
                      version: release.version,
                    },
                  }"
                  :prefetch="false"
                  class="cds--link"
                  >{{ release.marketplace.name }}</NuxtLink
                >
              </td>
              <td class="marketplace-table__publisher">
                {{ release.marketplace.publisher }}
              </td>
              <td>{{ release.version }}</td>
              <td>
                <MarketplaceProductStatus :release="release" configuration />
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <MarketplacePendingArchives
        v-if="!installations && pendingArchives.length"
        :archives="pendingArchives"
      />
    </section>
  </div>
</template>

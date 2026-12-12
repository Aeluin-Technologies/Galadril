<script setup lang="ts">
import type { RouteLocationRaw } from "vue-router";
import type { MarketplaceRelease } from "~/utils/marketplace";

const props = defineProps<{
  release: MarketplaceRelease;
  versions: readonly MarketplaceRelease[];
  releases: readonly MarketplaceRelease[];
  draft: boolean;
  configurationRoute?: RouteLocationRaw;
}>();
const emit = defineEmits<{
  version: [version: string];
  review: [release: MarketplaceRelease];
  edit: [release: MarketplaceRelease];
}>();
const { t } = useI18n();
const route = useRoute();
const metadata = computed(() => props.release.marketplace);
const options = computed(() =>
  props.versions.map(({ version }) => ({ value: version, label: version })),
);
const installation = computed(() => metadata.value.installation);
const installed = computed(() =>
  props.versions.filter(
    ({ state }) => state === "active" || state === "disabled",
  ),
);
const upgrading = computed(
  () =>
    props.release.state !== "active" &&
    installed.value.some(({ state }) => state === "active"),
);
const editable = computed(
  () =>
    props.release.state === "active" &&
    props.release.canManage &&
    !!installation.value?.inputs.length,
);
const action = computed(() => {
  if (props.release.state === "active") return "marketplace.beginDeactivate";
  if (props.draft) return "marketplace.productTabs.resume";
  if (upgrading.value) return "marketplace.productTabs.update";
  return props.release.state === "disabled"
    ? "marketplace.reactivate"
    : "marketplace.install";
});
const activeTab = ref("overview");
const tabs = computed(() =>
  [
    "overview",
    "permissions",
    "versions",
    ...(installation.value?.inputs.length ? ["inputs"] : []),
    ...(installation.value?.outputs.length ? ["outputs"] : []),
    ...(installation.value?.dependencies.length ? ["dependencies"] : []),
    "installations",
    ...(metadata.value.changelog?.length ? ["changelog"] : []),
  ].map((value) => ({ value, label: t(`marketplace.productTabs.${value}`) })),
);
const dependencies = computed(
  () =>
    installation.value?.dependencies.map((dependency) => ({
      ...dependency,
      approved: props.releases.find(
        ({ capabilityId, version }) =>
          capabilityId === dependency.capabilityId &&
          version === dependency.version,
      ),
    })) ?? [],
);
watch(tabs, (options) => {
  if (!options.some(({ value }) => value === activeTab.value))
    activeTab.value = "overview";
});
const inputValue = (id: string) => {
  const value = props.release.parameters?.[id];
  if (typeof value === "boolean")
    return t(
      value ? "marketplace.productTabs.yes" : "marketplace.productTabs.no",
    );
  return value ?? t("marketplace.productTabs.notSet");
};
const facts = computed(() =>
  [
    [
      t("marketplace.provenance"),
      t(`marketplace.origin.${metadata.value.origin}`),
    ],
    [
      t("marketplace.approval"),
      t(
        props.release.state === "unapproved"
          ? "marketplace.unapproved"
          : "marketplace.approved",
      ),
    ],
    [t("marketplace.capability"), props.release.capabilityId],
    [t("marketplace.category"), metadata.value.category],
    [t("marketplace.compatibility"), metadata.value.compatibility],
    [t("marketplace.license"), metadata.value.license],
  ].filter(([, value]) => value),
);
const access = computed(() => [
  {
    id: "permissions",
    title: t("marketplace.permissions"),
    items: metadata.value.permissions,
  },
  {
    id: "data",
    title: t("marketplace.dataCategories"),
    items: metadata.value.dataCategories,
  },
  {
    id: "destinations",
    title: t("marketplace.destinations"),
    items: metadata.value.destinations,
  },
]);
const details = computed(() =>
  [
    {
      id: "features",
      title: t("marketplace.features"),
      items: metadata.value.features,
    },
    {
      id: "requirements",
      title: t("marketplace.requirements"),
      items: metadata.value.requirements,
    },
  ].filter(({ items }) => items?.length),
);
</script>

<template>
  <div class="marketplace-content">
    <header class="marketplace-header marketplace-header--product">
      <NuxtLink
        :to="{
          path: '/marketplace',
          query:
            route.query.view === 'installations'
              ? { view: 'installations' }
              : {},
        }"
        :prefetch="false"
        class="cds--link marketplace-back"
      >
        <span
          class="marketplace-icon marketplace-icon--back"
          aria-hidden="true"
        />
        {{ $t("marketplace.title") }}
      </NuxtLink>
      <div class="marketplace-product-head">
        <div class="marketplace-product-head__identity">
          <MarketplaceProductIcon :icon="metadata.icon" />
          <div class="marketplace-product-head__title">
            <h1 tabindex="-1" class="ui-heading-page">
              {{ metadata.name }}
            </h1>
            <div class="marketplace-product-meta">
              <span>{{ metadata.publisher }}</span>
              <span>{{
                $t("marketplace.productTabs.releaseVersion", {
                  version: release.version,
                })
              }}</span>
            </div>
            <p class="marketplace-secondary">
              {{ metadata.description }}
            </p>
            <MarketplaceProductStatus :release="release" configuration />
          </div>
        </div>
        <div class="marketplace-product-head__actions">
          <NuxtLink
            v-if="configurationRoute"
            :to="configurationRoute"
            :prefetch="false"
            class="cds--link marketplace-config-link"
            >{{ $t("marketplace.configure") }}</NuxtLink
          >
          <UiButton
            v-if="editable"
            variant="secondary"
            @click="emit('edit', release)"
            >{{ $t("marketplace.productTabs.edit") }}</UiButton
          >
          <UiButton
            v-if="release.canManage && release.state !== 'unapproved'"
            :variant="release.state === 'active' ? 'danger' : 'primary'"
            @click="emit('review', release)"
            >{{ $t(action) }}</UiButton
          >
        </div>
      </div>
      <UiTabs
        v-model="activeTab"
        class="marketplace-navigation marketplace-product-tabs"
        :label="$t('marketplace.productTabs.releaseSections')"
        :options="tabs"
      />
    </header>
    <div
      class="cds--css-grid cds--css-grid--full-width marketplace-product-grid"
    >
      <div
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-11 marketplace-product__body"
        role="tabpanel"
        :aria-label="$t(`marketplace.productTabs.${activeTab}`)"
      >
        <template v-if="activeTab === 'overview'">
          <UiCard
            v-if="
              details.length ||
              (!metadata.readme && !metadata.illustrations?.length)
            "
            :title="$t('marketplace.overview')"
          >
            <p v-if="!details.length">{{ metadata.description }}</p>
            <div class="marketplace-text-grid marketplace-text-grid--two">
              <section
                v-for="group in details"
                :key="group.id"
                class="marketplace-content"
              >
                <h3 class="marketplace-label">{{ group.title }}</h3>
                <ul class="marketplace-list marketplace-secondary">
                  <li v-for="(value, index) in group.items" :key="index">
                    {{ value }}
                  </li>
                </ul>
              </section>
            </div>
          </UiCard>
          <UiCard
            v-if="metadata.readme || metadata.illustrations?.length"
            :title="$t('marketplace.documentation')"
          >
            <MarketplaceDocumentation
              :readme="metadata.readme"
              :illustrations="metadata.illustrations"
            />
          </UiCard>
        </template>
        <UiCard
          v-else-if="activeTab === 'permissions'"
          :title="$t('marketplace.requestedAccess')"
        >
          <div class="marketplace-text-grid marketplace-text-grid--three">
            <section
              v-for="group in access"
              :key="group.id"
              class="marketplace-content"
            >
              <h3 class="marketplace-label">{{ group.title }}</h3>
              <ul
                v-if="group.items?.length"
                class="marketplace-list marketplace-secondary"
              >
                <li v-for="(value, index) in group.items" :key="index">
                  {{ value }}
                </li>
              </ul>
              <p v-else class="marketplace-secondary">
                {{ $t("marketplace.notDeclared") }}
              </p>
            </section>
          </div>
        </UiCard>
        <UiCard
          v-else-if="activeTab === 'changelog'"
          :title="$t('marketplace.versionHistory')"
        >
          <ul class="marketplace-list">
            <li v-for="(entry, index) in metadata.changelog" :key="index">
              {{ entry }}
            </li>
          </ul>
        </UiCard>
        <UiCard
          v-else-if="activeTab === 'versions' || activeTab === 'installations'"
          :title="$t(`marketplace.productTabs.${activeTab}`)"
        >
          <UiEmptyState
            v-if="activeTab === 'installations' && !installed.length"
            :title="$t('marketplace.productTabs.noInstallations')"
            :description="metadata.description"
          />
          <div v-else class="marketplace-table-scroll">
            <UiTable>
              <thead>
                <tr>
                  <th scope="col">{{ $t("marketplace.version") }}</th>
                  <th scope="col">{{ $t("marketplace.status") }}</th>
                  <th scope="col">
                    {{ $t("marketplace.productTabs.actions") }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="candidate in activeTab === 'versions'
                    ? versions
                    : installed"
                  :key="candidate.version"
                >
                  <th scope="row">{{ candidate.version }}</th>
                  <td><MarketplaceProductStatus :release="candidate" /></td>
                  <td>
                    <span
                      v-if="candidate.version === release.version"
                      class="marketplace-secondary"
                      >{{ $t("marketplace.productTabs.currentVersion") }}</span
                    >
                    <UiButton
                      v-else
                      variant="ghost"
                      size="sm"
                      @click="emit('version', candidate.version)"
                    >
                      {{
                        $t("marketplace.productTabs.viewVersion", {
                          version: candidate.version,
                        })
                      }}
                    </UiButton>
                  </td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </UiCard>
        <UiCard
          v-else-if="activeTab === 'inputs'"
          :title="$t('marketplace.productTabs.inputs')"
        >
          <div class="marketplace-table-scroll">
            <UiTable>
              <thead>
                <tr>
                  <th scope="col">{{ $t("marketplace.productTabs.input") }}</th>
                  <th scope="col">
                    {{ $t("marketplace.productTabs.inputFormat") }}
                  </th>
                  <th
                    v-if="release.canManage && release.parameters"
                    scope="col"
                  >
                    {{ $t("marketplace.productTabs.savedValue") }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="input in installation?.inputs" :key="input.id">
                  <th scope="row">{{ input.label }}</th>
                  <td>
                    {{ $t(`marketplace.productTabs.inputType.${input.type}`) }}
                    <UiBadge v-if="input.required">{{
                      $t("marketplace.productTabs.required")
                    }}</UiBadge>
                  </td>
                  <td
                    v-if="release.canManage && release.parameters"
                    class="marketplace-break"
                  >
                    {{ inputValue(input.id) }}
                  </td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </UiCard>
        <UiCard
          v-else-if="activeTab === 'outputs'"
          :title="$t('marketplace.productTabs.outputs')"
        >
          <ul class="marketplace-list">
            <li v-for="output in installation?.outputs" :key="output">
              {{ output }}
            </li>
          </ul>
        </UiCard>
        <UiCard
          v-else-if="activeTab === 'dependencies'"
          :title="$t('marketplace.productTabs.dependencies')"
        >
          <div class="marketplace-table-scroll">
            <UiTable>
              <thead>
                <tr>
                  <th scope="col">{{ $t("marketplace.capability") }}</th>
                  <th scope="col">{{ $t("marketplace.version") }}</th>
                  <th scope="col">{{ $t("marketplace.status") }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="dependency in dependencies"
                  :key="dependency.capabilityId"
                >
                  <th scope="row" class="marketplace-break">
                    {{
                      dependency.approved?.marketplace.name ??
                      dependency.capabilityId
                    }}
                  </th>
                  <td>{{ dependency.version }}</td>
                  <td>
                    <MarketplaceProductStatus
                      v-if="dependency.approved"
                      :release="dependency.approved"
                    />
                    <UiBadge v-else tone="warning">{{
                      $t("marketplace.productTabs.dependencyUnavailable")
                    }}</UiBadge>
                  </td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </UiCard>
      </div>
      <aside
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-5 marketplace-product__release"
      >
        <UiCard :title="$t('marketplace.release')">
          <UiSelect
            :model-value="release.version"
            :label="$t('marketplace.versions')"
            :options="options"
            @update:model-value="
              (version) => {
                if (version) emit('version', version);
              }
            "
          />
          <dl class="marketplace-facts">
            <div
              v-for="[label, value] in facts"
              :key="label"
              class="marketplace-facts__row"
            >
              <dt class="marketplace-secondary">{{ label }}</dt>
              <dd class="marketplace-break">{{ value }}</dd>
            </div>
          </dl>
          <p
            v-if="!release.canManage && release.state !== 'unapproved'"
            class="marketplace-footnote"
          >
            {{ $t("marketplace.manageRequired") }}
          </p>
        </UiCard>
      </aside>
    </div>
  </div>
</template>

<script setup lang="ts">
import { company } from "~/data/company";
import MeasureChart from "../../../components/analytics/MeasureChart.vue";
import SiteMap from "../../../components/analytics/SiteMap.vue";
import PivotTable from "../../../components/analytics/PivotTable.vue";
import { useSalesSelection } from "../../../components/analytics/useSalesSelection";
import {
  aggregateSales,
  formatMeasure,
  metrics,
  monthLabel,
  type Metric,
  type WidgetDefinition,
} from "../../../components/analytics/model";

const {
  selection,
  records,
  select,
  clear,
  collection,
  saveCollection,
  restoreCollection,
  active,
} = useSalesSelection();
const metric = ref<Metric>("revenue");
const compareMeasures = ref(true);
const inspectedSite = ref("");
const inspectorOpen = ref(false);
const view = ref<"region" | "site">("site");
const months = [...new Set(company.sales.map(({ month }) => month))].sort();
const month = computed({
  get: () => selection.value.month || "all",
  set: (value: string) => {
    selection.value = {
      ...selection.value,
      month: value === "all" ? "" : value,
    };
  },
});
const chart = computed<WidgetDefinition>(() => ({
  id: "analysis-product",
  kind: "chart",
  title: "Sales by product",
  source: "sales-ledger",
  dimension: "product",
  measure: metric.value,
  aggregation: "sum",
  golRef: "commerce.Sale",
  width: "half",
  linkSelection: true,
}));
const scope = computed(() => {
  const parts = [
    company.sites
      .filter(({ id }) => selection.value.siteIds.includes(id))
      .map(({ name }) => name)
      .join(", "),
    company.products
      .filter(({ id }) => selection.value.productIds.includes(id))
      .map(({ name }) => name)
      .join(", "),
    selection.value.month ? monthLabel(selection.value.month) : "",
  ].filter(Boolean);
  return parts.join(" · ") || "All sites, products and months";
});
const selectedSite = computed(() =>
  company.sites.find(({ id }) => id === inspectedSite.value),
);
const siteRecords = computed(() =>
  records.value.filter(({ siteId }) => siteId === inspectedSite.value),
);
const openSite = (id: string) => {
  inspectedSite.value = id;
  inspectorOpen.value = true;
};

const regionTotals = computed(() =>
  [...new Set(company.sites.map(({ region }) => region))].map((region) => {
    const siteIds = company.sites
      .filter((site) => site.region === region)
      .map(({ id }) => id);
    const regionalRecords = records.value.filter(({ siteId }) =>
      siteIds.includes(siteId),
    );
    return {
      region,
      siteIds,
      sales: aggregateSales(regionalRecords, metric.value),
      observed: regionalRecords.length > 0,
    };
  }),
);
</script>

<template>
  <div class="grid min-w-0 gap-6">
    <UiPageHeader
      title="Sales analysis"
      eyebrow="Analyze / Shared analytical experience"
      :description="`Explore the synthetic sales ledger for ${company.name}. Site, product and month selections update linked views immediately.`"
    >
      <template #actions>
        <NuxtLink
          class="text-primary-foreground underline"
          to="/analyze/dashboards/sales-overview"
          >Open sales dashboard</NuxtLink
        >
      </template>
    </UiPageHeader>

    <section
      class="grid items-end gap-3 border-y border-border bg-surface p-4 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto]"
      aria-label="Global filters"
    >
      <UiSelect
        v-model="month"
        label="Month"
        :options="[
          { label: 'All months', value: 'all' },
          ...months.map((key) => ({ label: monthLabel(key), value: key })),
        ]"
      />
      <UiSelect
        v-model="metric"
        label="Chart measure"
        :options="[
          { label: metrics.revenue, value: 'revenue' },
          { label: metrics.units, value: 'units' },
        ]"
      />
      <UiButton variant="ghost" :disabled="!active" @click="clear"
        >Clear filters</UiButton
      >
      <p
        class="text-ui-meta text-muted sm:col-span-3"
        role="status"
        aria-label="Active analytical scope"
      >
        {{ scope }}
      </p>
    </section>

    <div class="grid gap-px border border-border bg-border sm:grid-cols-3">
      <div class="bg-surface p-4">
        <p class="text-ui text-muted">Net revenue</p>
        <p class="ui-kpi-value">
          {{ formatMeasure(aggregateSales(records, "revenue"), "revenue") }}
        </p>
      </div>
      <div class="bg-surface p-4">
        <p class="text-ui text-muted">Units sold</p>
        <p class="ui-kpi-value">
          {{ formatMeasure(aggregateSales(records, "units"), "units") }}
        </p>
      </div>
      <div class="bg-surface p-4">
        <p class="text-ui text-muted">Sales observations</p>
        <p class="ui-kpi-value">{{ records.length }}</p>
      </div>
    </div>

    <div class="grid min-w-0 gap-4 xl:grid-cols-2">
      <UiCard
        title="Sites"
        description="Select one or more H3 cells to study their sales."
      >
        <SiteMap
          :selected="selection.siteIds"
          interactive
          @select="select('site', $event)"
        />
      </UiCard>
      <UiCard
        title="Sales by product"
        description="Select products to filter the pivot, totals and dashboard widgets."
      >
        <MeasureChart
          :definition="chart"
          :records="records"
          :selected="selection.productIds"
          interactive
          @select="select"
        />
      </UiCard>
    </div>

    <UiCard
      title="Sales pivot"
      description="Drill from a regional summary into sites and inspect the source records."
    >
      <template #actions>
        <UiButton
          variant="ghost"
          size="sm"
          :aria-pressed="view === 'region'"
          @click="view = 'region'"
          >By region</UiButton
        >
        <UiButton
          variant="ghost"
          size="sm"
          :aria-pressed="view === 'site'"
          @click="view = 'site'"
          >By site</UiButton
        >
      </template>
      <div v-if="view === 'region'" class="overflow-x-auto">
        <UiTable aria-label="Revenue by region">
          <thead>
            <tr>
              <th scope="col">Region</th>
              <th scope="col">{{ metrics[metric] }}</th>
              <th scope="col">Detail</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in regionTotals" :key="row.region">
              <th scope="row">{{ row.region }}</th>
              <td>
                {{ row.observed ? formatMeasure(row.sales, metric) : "—" }}
              </td>
              <td>
                <UiButton
                  variant="ghost"
                  size="sm"
                  @click="
                    selection = { ...selection, siteIds: row.siteIds };
                    view = 'site';
                  "
                  >See sites</UiButton
                >
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <template v-else>
        <UiCheckbox
          v-model="compareMeasures"
          label="Show revenue and units"
          class="mb-3"
        />
        <PivotTable
          :records="records"
          :measures="compareMeasures ? ['revenue', 'units'] : [metric]"
          drilldown
          @inspect="openSite"
          @filter="select('product', $event)"
        />
      </template>
    </UiCard>

    <UiCard
      title="Shared collection"
      description="Keep the current selection ready for the dashboard. The demo collection lasts for this session."
    >
      <div class="flex flex-wrap items-center gap-3">
        <UiButton
          variant="secondary"
          :disabled="!active"
          @click="saveCollection"
          >Save selection</UiButton
        >
        <UiButton
          variant="ghost"
          :disabled="!collection"
          @click="restoreCollection"
          >Restore saved selection</UiButton
        >
        <span v-if="collection" role="status" class="text-ui text-muted"
          >Sales review selection saved for this session.</span
        >
      </div>
    </UiCard>

    <UiInspector
      v-model:open="inspectorOpen"
      :title="selectedSite?.name ?? 'Site provenance'"
    >
      <div v-if="selectedSite" class="grid gap-4 px-4 pb-4">
        <p>
          {{ selectedSite.region }} ·
          <span class="font-mono">{{ selectedSite.id }}</span>
        </p>
        <dl class="grid gap-2 text-ui">
          <dt class="text-muted">Source</dt>
          <dd>Synthetic sales ledger</dd>
          <dt class="text-muted">Object reference</dt>
          <dd class="font-mono">commerce.Sale.site</dd>
          <dt class="text-muted">Matching observations</dt>
          <dd>{{ siteRecords.length }}</dd>
          <dt class="text-muted">Net revenue</dt>
          <dd>
            {{
              formatMeasure(aggregateSales(siteRecords, "revenue"), "revenue")
            }}
          </dd>
        </dl>
        <NuxtLink
          class="text-primary-foreground underline"
          :to="{
            path: '/explore/objects',
            query: { object: selectedSite.id, view: 'table' },
          }"
          >Explore this site</NuxtLink
        >
      </div>
    </UiInspector>
  </div>
</template>

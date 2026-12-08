<script setup lang="ts">
import OpsSectionNav from "~/components/operations/SectionNav.vue";
import { runs, signalTone, sources } from "~/components/operations/fixtures";
import type { DemoSource } from "~/components/operations/fixtures";
import { company } from "~/data/company";

const route = useRoute();
const source = computed(() => sources.find(({ id }) => id === route.params.id));
const sections = [
  { id: "overview", label: "Overview" },
  { id: "history", label: "Ingestion history" },
  { id: "data", label: "Data sample" },
  { id: "quality", label: "Quality and lineage" },
  { id: "configuration", label: "Configuration" },
];
const view = computed(
  () => sections.find(({ id }) => route.query.view === id)?.id ?? "overview",
);
const cadenceOptions: readonly {
  label: string;
  value: DemoSource["cadence"];
}[] = [
  { label: "Hourly", value: "Hourly" },
  { label: "Daily", value: "Daily" },
  { label: "Manual", value: "Manual" },
];
const draft = ref<DemoSource["cadence"]>("Manual");
const settings = useState<
  Partial<Record<DemoSource["id"], DemoSource["cadence"]>>
>("demo-source-cadence", () => ({}));
const saved = ref(false);
const saveCadence = () => {
  if (!source.value || source.value.state === "Restricted") return;
  settings.value[source.value.id] = draft.value;
  saved.value = true;
};
watch(
  source,
  (current) => {
    if (current) draft.value = settings.value[current.id] ?? current.cadence;
    saved.value = false;
  },
  { immediate: true },
);

const sample = computed(() =>
  company.sales.slice(0, 8).map((row) => ({
    ...row,
    site: company.sites.find(({ id }) => id === row.siteId)?.name ?? row.siteId,
    product:
      company.products.find(({ id }) => id === row.productId)?.name ??
      row.productId,
  })),
);
const displayNumber = new Intl.NumberFormat("en");
const documents = [
  {
    id: "delivery-register",
    source: "sales-ledger",
    title: "Lyon delivery register",
    publication: "Recorded evidence",
    description:
      "Sales observations in this sample were reconciled against the Lyon delivery register.",
  },
  {
    id: "stock-check",
    source: "inventory-feed",
    title: "Lille stock reconciliation",
    publication: "Indexing",
    description:
      "The stock snapshot includes a reconciliation record for the Lille distribution centre.",
  },
  {
    id: "carrier-notice",
    source: "returns-import",
    title: "Nantes carrier notice",
    publication: "Unavailable",
    description:
      "The source record is referenced by the returns import. Its preview awaits a valid import.",
  },
];
const selectedDocument = computed(() =>
  documents.find(
    ({ id, source: sourceId }) =>
      id === route.query.document && sourceId === source.value?.id,
  ),
);
</script>

<template>
  <div v-if="source" class="space-y-6">
    <UiPageHeader
      eyebrow="Explore / Data sources"
      :title="source.name"
      :description="source.description"
    >
      <template #actions
        ><NuxtLink to="/explore/sources" class="cds--link"
          >All sources</NuxtLink
        ></template
      >
    </UiPageHeader>
    <OpsSectionNav label="Source views" :active="view" :entries="sections" />
    <UiAlert
      v-if="source.state === 'Restricted'"
      tone="danger"
      title="Restricted source"
    >
      The demo collaborator can view catalogue metadata. Document and
      configuration access require a source steward.
    </UiAlert>
    <template v-if="view === 'overview'">
      <section class="grid gap-6 bg-surface p-4 lg:grid-cols-[2fr_1fr]">
        <div class="space-y-4">
          <h2 class="ui-heading-section">Source details</h2>
          <dl class="grid gap-4 text-ui sm:grid-cols-2">
            <div>
              <dt class="text-muted">Connector</dt>
              <dd>{{ source.connector }}</dd>
            </div>
            <div>
              <dt class="text-muted">Owner</dt>
              <dd>{{ source.owner }}</dd>
            </div>
            <div>
              <dt class="text-muted">Ingestion cadence</dt>
              <dd>{{ settings[source.id] ?? source.cadence }}</dd>
            </div>
            <div>
              <dt class="text-muted">Index status</dt>
              <dd>
                <UiBadge :tone="signalTone[source.state]" variant="status">{{
                  source.state
                }}</UiBadge>
              </dd>
            </div>
          </dl>
        </div>
        <div v-if="source.id === 'sales-ledger'" class="space-y-4">
          <h2 class="ui-heading-section">Downstream use</h2>
          <ul class="space-y-2 text-ui">
            <li>
              <NuxtLink
                class="cds--link"
                :to="{
                  path: '/build/registry',
                  query: { resource: company.salesPipelineId },
                }"
                >Sales ingestion pipeline</NuxtLink
              >
            </li>
            <li>
              <NuxtLink class="cds--link" to="/explore/objects"
                >Sales observations and related objects</NuxtLink
              >
            </li>
            <li>
              <NuxtLink
                class="cds--link"
                :to="`/analyze/dashboards/${company.salesDashboardId}`"
                >Financial and operations dashboards</NuxtLink
              >
            </li>
          </ul>
        </div>
      </section>
      <UiAlert
        v-if="source.state === 'Indexing'"
        title="Index build in progress"
        >The snapshot has been acquired. Its search index and analysis are
        awaiting publication.</UiAlert
      >
      <UiAlert
        v-if="source.state === 'Action required'"
        tone="warning"
        title="Product mapping required"
        >The last import stopped because its source product codes could not be
        resolved.</UiAlert
      >
    </template>

    <template v-else-if="source.state !== 'Restricted'">
      <section v-if="view === 'history'" class="min-w-0 bg-surface">
        <h2 class="ui-heading-section p-4">Ingestion history</h2>
        <div v-if="source.id === 'sales-ledger'" class="overflow-x-auto">
          <UiTable>
            <caption class="sr-only">
              Sales ledger ingestion history
            </caption>
            <thead>
              <tr>
                <th scope="col">Execution</th>
                <th scope="col">Started</th>
                <th scope="col">Outcome</th>
                <th scope="col">Published records</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="run in runs" :key="run.id">
                <th scope="row">
                  <NuxtLink
                    :to="`/operate/runs/${run.id}`"
                    class="cds--link font-mono"
                    >{{ run.id }}</NuxtLink
                  >
                </th>
                <td>{{ run.started }}</td>
                <td>
                  <UiBadge :tone="signalTone[run.outcome]" variant="status">{{
                    run.outcome
                  }}</UiBadge>
                </td>
                <td>{{ displayNumber.format(run.accepted) }}</td>
              </tr>
            </tbody>
          </UiTable>
        </div>
        <UiEmptyState
          v-else
          title="No completed ingestion history"
          description="This source has no completed ingestion entries in the demonstration snapshot."
        />
      </section>

      <section v-else-if="view === 'data'" class="min-w-0 bg-surface">
        <h2 class="ui-heading-section p-4">Data sample</h2>
        <div
          v-if="selectedDocument"
          class="space-y-2 border-y border-layer-border p-4 text-ui"
        >
          <h3 class="font-semibold">{{ selectedDocument.title }}</h3>
          <UiBadge>{{ selectedDocument.publication }}</UiBadge>
          <p>{{ selectedDocument.description }}</p>
        </div>
        <div v-if="source.id === 'sales-ledger'" class="overflow-x-auto">
          <UiTable>
            <caption class="sr-only">
              Sales ledger sample
            </caption>
            <thead>
              <tr>
                <th scope="col">Period</th>
                <th scope="col">Establishment</th>
                <th scope="col">Product</th>
                <th scope="col">Units</th>
                <th scope="col">Revenue (EUR)</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in sample"
                :key="`${row.month}-${row.siteId}-${row.productId}`"
              >
                <td>{{ row.month }}</td>
                <td>{{ row.site }}</td>
                <td>{{ row.product }}</td>
                <td>{{ displayNumber.format(row.units) }}</td>
                <td>{{ displayNumber.format(row.revenue) }}</td>
              </tr>
            </tbody>
          </UiTable>
        </div>
        <UiEmptyState
          v-else
          :title="
            source.state === 'Indexing'
              ? 'Indexing data sample'
              : 'No sample available'
          "
          description="Sample exploration becomes available after indexing a valid snapshot."
        />
      </section>

      <section v-else-if="view === 'quality'" class="space-y-5 bg-surface p-4">
        <h2 class="ui-heading-section">Quality and lineage</h2>
        <template v-if="source.id === 'sales-ledger'">
          <UiAlert
            tone="success"
            title="Latest published batch passed validation"
          >
            Required currency, establishment and product checks passed in
            <NuxtLink class="cds--link" to="/operate/runs/run-1048"
              >run-1048</NuxtLink
            >.
          </UiAlert>
          <ol class="grid gap-3 text-ui sm:grid-cols-3">
            <li class="border border-layer-border p-3">
              <strong>1. Origin</strong>
              <p>Sales ledger snapshot</p>
            </li>
            <li class="border border-layer-border p-3">
              <strong>2. Transformation</strong>
              <p>
                <NuxtLink
                  class="cds--link"
                  :to="{
                    path: '/build/registry',
                    query: { resource: company.salesPipelineId },
                  }"
                  >Sales ingestion</NuxtLink
                >
                · pipe-037
              </p>
            </li>
            <li class="border border-layer-border p-3">
              <strong>3. Curated records</strong>
              <p>
                <NuxtLink class="cds--link" to="/explore/objects"
                  >Sales observations</NuxtLink
                >
              </p>
            </li>
          </ol>
        </template>
        <UiEmptyState
          v-else
          title="No published quality report"
          description="Quality and lineage details are available for the published sales ledger in this demo."
        />
      </section>

      <form
        v-else
        class="max-w-2xl space-y-4 bg-surface p-4"
        @submit.prevent="saveCadence"
      >
        <h2 class="ui-heading-section">Source configuration</h2>
        <p class="text-ui text-muted">Changes are kept in this demo session.</p>
        <UiSelect
          v-model="draft"
          label="Ingestion cadence"
          :options="cadenceOptions"
          @update:model-value="saved = false"
        />
        <UiButton type="submit">Save local configuration</UiButton>
        <UiAlert v-if="saved" tone="success" title="Configuration saved locally"
          >The preview now shows the selected cadence.</UiAlert
        >
      </form>
    </template>
  </div>
  <UiEmptyState
    v-else
    title="Source unavailable"
    description="This source identifier does not exist in the demo catalogue."
  >
    <NuxtLink class="cds--link" to="/explore/sources">All sources</NuxtLink>
  </UiEmptyState>
</template>

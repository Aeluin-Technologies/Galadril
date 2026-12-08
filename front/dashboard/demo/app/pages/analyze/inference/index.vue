<script setup lang="ts">
import { company } from "~/data/company";
import ForecastPanel from "~/components/labs/ForecastPanel.vue";
import {
  backtests,
  inferenceHistory,
  models,
  type ModelId,
} from "~/components/labs/fixtures";

const viewOptions = [
  { id: "result", name: "Latest result" },
  { id: "backtests", name: "Compare backtests" },
  { id: "history", name: "Run history" },
] as const;
type View = (typeof viewOptions)[number]["id"];
const selected = ref<ModelId>("sales-forecast");
const view = ref<View>("result");
const model = computed(() => models.find(({ id }) => id === selected.value));
const runs = computed(() =>
  inferenceHistory.filter(({ modelId }) => modelId === selected.value),
);
const selectView = (value: string) => {
  const match = viewOptions.find((option) => option.id === value);
  if (match) view.value = match.id;
};
const config = ref(false);
const showProvenance = ref(false);
const scope = ref("all-sites");
const scopeOptions = computed(() => [
  { value: "all-sites", label: "All sites" },
  ...company.sites.map(({ id, name }) => ({ value: id, label: name })),
]);
const configuration = ref<{ model: string; scope: string }>();

onMounted(async () => {
  await import("@carbon/web-components/es/components/tile/radio-tile.js");
  await import("@carbon/web-components/es/components/tile/tile-group.js");
});

const selectModel = (event: Event) => {
  if (!(event instanceof CustomEvent)) return;
  const detail: unknown = event.detail;
  if (!detail || typeof detail !== "object") return;
  // Carbon reports clicks and arrow-key navigation through the same event.
  const tile =
    "nextSibling" in detail
      ? detail.nextSibling
      : "target" in detail
        ? detail.target
        : undefined;
  if (!(tile instanceof HTMLElement)) return;
  const item = models.find(({ id }) => id === tile.getAttribute("value"));
  if (!item || item.id === selected.value) return;
  selected.value = item.id;
  view.value = "result";
  config.value = false;
  configuration.value = undefined;
};
const saveConfiguration = () => {
  const site = scopeOptions.value.find(({ value }) => value === scope.value);
  if (!model.value || !site) return;
  configuration.value = { model: model.value.name, scope: site.label };
  config.value = false;
};
</script>

<template>
  <div class="space-y-6">
    <UiPageHeader
      eyebrow="Analyze"
      title="Inference Studio"
      description="Inspect saved model results, predictive uncertainty and evaluation history."
    >
      <template #actions>
        <UiButton variant="secondary" @click="config = true">
          Configure sample
        </UiButton>
      </template>
    </UiPageHeader>

    <p
      v-if="configuration"
      role="status"
      class="border-l-4 border-border bg-surface p-4 text-ui"
    >
      Local configuration saved for {{ configuration.model }} ·
      {{ configuration.scope }}. Saved fixture results are unchanged.
    </p>

    <div
      class="grid min-w-0 items-start gap-4 lg:grid-cols-[17rem_minmax(0,1fr)]"
    >
      <component
        :is="'cds-tile-group'"
        role="radiogroup"
        aria-labelledby="model-catalog-heading"
        class="model-catalog"
        @cds-current-radio-tile-selection="selectModel"
      >
        <legend id="model-catalog-heading" slot="legend">Model catalog</legend>
        <component
          :is="'cds-radio-tile'"
          v-for="item in models"
          :key="item.id"
          name="inference-model"
          :value.attr="item.id"
          :selected.prop="selected === item.id"
          class="model-catalog__tile"
        >
          <span class="model-catalog__name">{{ item.name }}</span>
          <span class="model-catalog__capability">{{ item.capability }}</span>
        </component>
      </component>

      <div v-if="model" class="min-w-0 space-y-4">
        <UiCard
          :title="model.name"
          :description="`${model.capability} · v${model.version}`"
        >
          <template #actions>
            <UiBadge variant="status">Saved snapshot</UiBadge>
            <UiButton size="sm" variant="ghost" @click="showProvenance = true"
              >Provenance</UiButton
            >
          </template>
          <dl class="grid gap-x-6 gap-y-3 md:grid-cols-3">
            <div>
              <dt class="text-ui-meta text-muted">Inputs</dt>
              <dd class="mt-1 text-ui">{{ model.inputs }}</dd>
            </div>
            <div>
              <dt class="text-ui-meta text-muted">Outputs</dt>
              <dd class="mt-1 text-ui">{{ model.outputs }}</dd>
            </div>
            <div>
              <dt class="text-ui-meta text-muted">Evaluation</dt>
              <dd class="mt-1 text-ui">{{ model.metric }}</dd>
            </div>
          </dl>
        </UiCard>

        <UiTabs
          :model-value="view"
          :options="
            viewOptions.map((option) => ({
              value: option.id,
              label: option.name,
              disabled:
                option.id === 'backtests' && selected !== 'sales-forecast',
            }))
          "
          label="Model result views"
          @update:model-value="selectView"
        />

        <template v-if="view === 'result'">
          <ForecastPanel v-if="selected === 'sales-forecast'" />
          <UiCard
            v-else
            title="Sample output"
            description="Saved synthetic result"
          >
            <p class="text-ui">{{ model.example }}</p>
          </UiCard>
        </template>

        <UiCard
          v-else-if="view === 'backtests'"
          title="Model backtests"
          description="Shared rolling-origin fixture · 3-month horizon"
        >
          <div class="overflow-x-auto">
            <UiTable>
              <caption class="sr-only">
                Model backtests
              </caption>
              <thead>
                <tr>
                  <th scope="col">Model version</th>
                  <th scope="col">WAPE</th>
                  <th scope="col">MAE</th>
                  <th scope="col">P10–P90 coverage</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in backtests" :key="row.name">
                  <th scope="row">{{ row.name }}</th>
                  <td>{{ row.wape }}</td>
                  <td>{{ row.mae }}</td>
                  <td>{{ row.coverage }}</td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </UiCard>

        <UiCard v-else title="Run history">
          <div class="overflow-x-auto">
            <UiTable>
              <caption class="sr-only">
                Saved model runs
              </caption>
              <thead>
                <tr>
                  <th scope="col">Snapshot</th>
                  <th scope="col">Date</th>
                  <th scope="col">Status</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="run in runs" :key="run.id">
                  <th scope="row">
                    <code>{{ run.id }}</code>
                  </th>
                  <td>{{ run.date }}</td>
                  <td>{{ run.status }}</td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </UiCard>
      </div>
    </div>

    <UiCarbonModal
      v-model:open="config"
      title="Configure sample inference"
      description="Choose a site collection for this local configuration preview."
      confirm-label="Save local configuration"
      @submit="saveConfiguration"
    >
      <p v-if="model" class="text-ui">
        {{ model.name }} · v{{ model.version }}
      </p>
      <UiSelect
        v-model="scope"
        label="Site collection"
        :options="scopeOptions"
        data-modal-primary-focus
        data-dialog-primary-focus
        autofocus
      />
      <p class="text-ui-meta text-muted">
        This demo stores the configuration in memory. It does not submit an
        inference.
      </p>
    </UiCarbonModal>

    <UiInspector v-model:open="showProvenance" title="Result provenance">
      <div v-if="model" class="space-y-4 p-4">
        <p class="text-ui">{{ model.provenance }}</p>
        <NuxtLink
          class="text-primary-foreground underline"
          to="/explore/sources"
          >Inspect data sources</NuxtLink
        >
      </div>
    </UiInspector>
  </div>
</template>

<style scoped>
.model-catalog legend,
.model-catalog__name,
.model-catalog__capability {
  display: block;
}

.model-catalog legend {
  margin-block-end: var(--ui-space-03);
  font-weight: 600;
}

.model-catalog__tile + .model-catalog__tile {
  margin-block-start: var(--ui-space-03);
}

.model-catalog__tile::part(label) {
  padding-inline-end: var(--ui-space-07);
}

.model-catalog__name {
  font-weight: 600;
}

.model-catalog__capability {
  color: var(--cds-text-secondary);
}
</style>

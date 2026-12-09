<script setup lang="ts">
import LabNavigation from "~/components/labs/LabNavigation.vue";
import RelationshipGraph from "~/components/labs/RelationshipGraph.vue";
import {
  causalRelations,
  formatEuro,
  scenarioResults,
  type Capacity,
  type CausalRelationId,
  type Demand,
} from "~/components/labs/fixtures";

type Scenario = (typeof scenarioResults)[number];
const reference = ref<Scenario["id"]>("base");
const references = scenarioResults.map(({ id, name }) => ({
  label: name,
  value: id,
}));
const base = computed(
  () =>
    scenarioResults.find(({ id }) => id === reference.value) ??
    scenarioResults[0],
);
const demand = ref<Demand>(0);
const capacity = ref<Capacity>(10);
const results = ref<Scenario>(scenarioResults[1]);
const relation = ref<CausalRelationId>("dispatch");
const loaded = ref(false);
const draftPending = computed(
  () =>
    demand.value !== results.value.demand ||
    capacity.value !== results.value.capacity,
);
const inspected = computed(() =>
  causalRelations.find(({ id }) => relation.value === id),
);
const loadResults = () => {
  const match = scenarioResults.find(
    (row) => row.demand === demand.value && row.capacity === capacity.value,
  );
  if (!match) return;
  results.value = match;
  loaded.value = true;
};
const rows = computed(() => [
  {
    label: "Late shipments",
    baseline: `${base.value.late}%`,
    selected: `${results.value.late}%`,
  },
  {
    label: "Backlog",
    baseline: `${base.value.backlog} orders`,
    selected: `${results.value.backlog} orders`,
  },
  {
    label: "Added cost",
    baseline: formatEuro(base.value.cost),
    selected: formatEuro(results.value.cost),
  },
]);
const sensitivityMetric = ref<"late" | "backlog">("late");
const sensitivity = computed(() =>
  scenarioResults.filter(
    ({ capacity: extraCapacity }) => extraCapacity === results.value.capacity,
  ),
);
</script>

<template>
  <div class="space-y-6">
    <UiPageHeader
      eyebrow="Analyze"
      title="Scenario Lab"
      description="Compare predefined logistics outcomes with the baseline and inspect their trade-offs."
    />
    <LabNavigation />
    <div
      class="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(24rem,2fr)]"
    >
      <div class="min-w-0 space-y-4">
        <UiCard
          title="Dispatch network"
          description="Synthetic logistics case study · four-week planning horizon"
        >
          <RelationshipGraph
            :selected="relation"
            :values="{
              dispatch: `+${results.capacity}% capacity`,
              stock: 'Reference inventory',
              observational: `+${results.demand}% demand`,
            }"
            :outcome="`${results.late}%`"
            @select="relation = $event"
          />
          <p v-if="inspected" class="mt-3 text-ui">
            <strong>{{ inspected.from }}.</strong> {{ inspected.assumption }}
          </p>
        </UiCard>

        <UiCard
          title="Sensitivity"
          description="Compare the two saved demand levels at the selected capacity."
        >
          <div class="space-y-4">
            <UiSelect
              v-model="sensitivityMetric"
              label="Measure"
              :options="[
                { value: 'late', label: 'Late shipments' },
                { value: 'backlog', label: 'Backlog' },
              ]"
            />
            <UiTable>
              <caption class="sr-only">
                Sensitivity by demand increase
              </caption>
              <thead>
                <tr>
                  <th scope="col">Demand increase</th>
                  <th scope="col">Outcome</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in sensitivity" :key="row.id">
                  <th scope="row">+{{ row.demand }}%</th>
                  <td>
                    {{
                      sensitivityMetric === "late"
                        ? `${row.late}%`
                        : `${row.backlog} orders`
                    }}
                  </td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </UiCard>
      </div>

      <UiCard
        title="Scenario inspector"
        description="Compare a saved model snapshot with the reference."
      >
        <div class="space-y-4">
          <section aria-labelledby="sample-actions">
            <h3 id="sample-actions" class="mb-3 text-ui-section">Actions</h3>
            <form class="space-y-4" @submit.prevent="loadResults">
              <UiSelect
                v-model="reference"
                label="Reference sample"
                :options="references"
              />
              <div class="grid gap-4 sm:grid-cols-2">
                <UiSelect
                  v-model="demand"
                  label="Demand increase"
                  :options="[
                    { value: 0, label: '0%' },
                    { value: 15, label: '+15%' },
                  ]"
                />
                <UiSelect
                  v-model="capacity"
                  label="Dispatch capacity"
                  :options="[
                    { value: 0, label: 'Current staffing' },
                    { value: 10, label: '+10% evening shift' },
                  ]"
                />
              </div>
              <UiButton type="submit" :disabled="!draftPending"
                >Load sample results</UiButton
              >
            </form>
            <p
              v-if="loaded || draftPending"
              role="status"
              class="mt-3 text-ui text-muted"
            >
              {{
                draftPending
                  ? "Pending parameters. The table shows the last loaded sample."
                  : `Precomputed results loaded for ${results.name}.`
              }}
            </p>
          </section>

          <section
            aria-labelledby="sample-models"
            class="space-y-3 border-t border-border pt-4"
          >
            <h3 id="sample-models" class="text-ui-section">Models</h3>
            <p class="font-mono text-ui-meta text-muted">
              shipment-delay-snapshot · v1.2.0
            </p>
            <div class="overflow-x-auto">
              <UiTable>
                <caption class="sr-only">
                  Scenario comparison
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Outcome</th>
                    <th scope="col">{{ base.name }}</th>
                    <th scope="col">{{ results.name }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in rows" :key="row.label">
                    <th scope="row">{{ row.label }}</th>
                    <td>{{ row.baseline }}</td>
                    <td>{{ row.selected }}</td>
                  </tr>
                </tbody>
              </UiTable>
            </div>
            <p class="text-ui">{{ results.tradeOff }}</p>
            <p class="text-ui text-muted">
              <strong>Risk.</strong> {{ results.mainRisk }}
            </p>
          </section>
        </div>
      </UiCard>
    </div>
  </div>
</template>

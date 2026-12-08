<script setup lang="ts">
import LabNavigation from "~/components/labs/LabNavigation.vue";
import { formatEuro, recommendations } from "~/components/labs/fixtures";

const metric = ref<"gain" | "cost">("gain");
const choices = computed(() =>
  [...recommendations].sort((first, second) =>
    metric.value === "gain"
      ? second.gain - first.gain
      : first.cost - second.cost,
  ),
);
const selected = ref<(typeof recommendations)[number]>(recommendations[0]);
const showInspector = ref(false);
const inspect = (item: (typeof recommendations)[number]) => {
  selected.value = item;
  showInspector.value = true;
};
</script>

<template>
  <div class="space-y-6">
    <UiPageHeader
      eyebrow="Analyze"
      title="Optimization Studio"
      description="Review saved proposals to reduce shipment delays and track their synthetic pilot outcomes."
    />
    <LabNavigation />
    <UiCard
      title="Recommendation backlog"
      description="Precomputed examples for illustrative trade-offs. Use the ranking to compare candidates before opening a proposal."
    >
      <template #actions>
        <div class="min-w-52">
          <UiSelect
            v-model="metric"
            label="Rank by"
            :options="[
              { value: 'gain', label: 'Largest expected saving' },
              { value: 'cost', label: 'Lowest cost' },
            ]"
          />
        </div>
      </template>
      <div class="overflow-x-auto">
        <UiTable>
          <caption class="sr-only">
            Ranked synthetic optimization recommendations
          </caption>
          <thead>
            <tr>
              <th scope="col">Recommendation</th>
              <th scope="col">Bottleneck</th>
              <th scope="col">Expected saving</th>
              <th scope="col">Added cost</th>
              <th scope="col">Synthetic observations</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in choices" :key="item.id">
              <th scope="row">
                <UiButton
                  variant="ghost"
                  size="sm"
                  align="start"
                  @click="inspect(item)"
                >
                  {{ item.title }}
                </UiButton>
              </th>
              <td>{{ item.bottleneck }}</td>
              <td>{{ item.gain }} min / shipment</td>
              <td>{{ formatEuro(item.cost) }}</td>
              <td>{{ item.observed }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </UiCard>
    <UiInspector v-model:open="showInspector" :title="selected.title">
      <dl class="space-y-4 p-4">
        <div>
          <dt class="text-ui-meta text-muted">Constraint</dt>
          <dd class="text-ui">{{ selected.constraint }}</dd>
        </div>
        <div>
          <dt class="text-ui-meta text-muted">Implementation risk</dt>
          <dd class="text-ui">{{ selected.risk }}</dd>
        </div>
        <div>
          <dt class="text-ui-meta text-muted">Observed outcome fixture</dt>
          <dd class="text-ui">{{ selected.observed }}</dd>
        </div>
      </dl>
      <NuxtLink
        class="mx-4 text-ui text-primary-foreground underline"
        to="/operate/runs"
      >
        Explore pipeline execution history
      </NuxtLink>
    </UiInspector>
  </div>
</template>

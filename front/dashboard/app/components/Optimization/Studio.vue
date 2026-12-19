<script setup lang="ts">
import type { ScenarioReport } from "~/utils/scenario";
import { encodeProblem } from "~/utils/optimization";
const props = defineProps<{
  scenario: ScenarioReport;
  scopes: { value: string; label: string }[];
}>();
const { t } = useI18n();
const search = computed(() => props.scenario.optimization);
const program = computed(() => {
  const draft = search.value?.draft ?? props.scenario.proposal;
  return draft
    ? JSON.stringify(encodeProblem(draft, props.scenario.plan), null, 2)
    : "";
});
const labels = computed(
  () => new Map(props.scopes.map((item) => [item.value, item.label])),
);
const filters = computed(() =>
  Array.from(new Set(props.scenario.opportunities.map((o) => o.source))).map(
    (value) => ({ value, label: value }),
  ),
);
const fields = [
  "classes",
  "capabilities",
  "requirements",
  "guarantees",
] as const;
const source = ref("");
const opportunities = computed(() =>
  props.scenario.opportunities.filter(
    (o) => !source.value || o.source === source.value,
  ),
);
</script>
<template>
  <section
    v-if="search || program || scenario.opportunities.length"
    data-optimization-studio
    :data-evaluated="search?.evaluated"
    :data-selected="search?.selected ?? ''"
    class="grid min-w-0 gap-4 border-t border-layer-border pt-4"
  >
    <header>
      <h3 class="ui-heading-section">{{ t("optimization.title") }}</h3>
      <p class="text-sm">{{ t("optimization.isolated") }}</p>
    </header>
    <template v-if="scenario.opportunities.length">
      <UiSelect
        v-if="filters.length > 1"
        v-model="source"
        :label="t('optimization.signal')"
        :options="[{ value: '', label: t('optimization.all') }, ...filters]"
      />
      <div class="overflow-x-auto">
        <UiTable>
          <caption class="text-start">
            {{
              t("optimization.opportunities")
            }}
          </caption>
          <thead>
            <tr>
              <th
                v-for="k in [
                  'signal',
                  'partition',
                  'metric',
                  'observed',
                  'priority',
                  'levers',
                ]"
                :key="k"
                scope="col"
              >
                {{ t("optimization." + k) }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, i) in opportunities" :key="i">
              <th scope="row">{{ row.source }}</th>
              <td :title="row.node">{{ labels.get(row.node) ?? row.node }}</td>
              <td>{{ row.metric }}</td>
              <td>{{ row.value }}</td>
              <td>{{ row.priority }}</td>
              <td>{{ row.levers.join(", ") }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </template>
    <details v-if="program" :open="!search">
      <summary class="cursor-pointer">
        {{ t(search ? "optimization.program" : "optimization.proposal") }}
      </summary>
      <p>{{ t("optimization.transfer") }}</p>
      <pre class="max-h-80 overflow-auto bg-layer p-3 text-ui-meta">{{
        program
      }}</pre>
    </details>
    <template v-if="search">
      <div role="status" class="grid gap-1">
        <h4 class="ui-heading-section">
          {{ t("optimization." + search.status) }} ·
          {{ search.selected ?? t("optimization.none") }}
        </h4>
        <p>
          {{
            t("optimization.progress", {
              done: search.evaluated,
              total: search.cardinality,
              reused: search.reused,
              work: search.work,
            })
          }}
        </p>
        <p v-if="search.stochastic">{{ t("optimization.sample") }}</p>
        <p v-if="!search.exhaustive">
          {{
            t(
              search.evaluated >= 64
                ? "optimization.capped"
                : "optimization.resume",
            )
          }}
        </p>
      </div>
      <OptimizationComparison
        :search="search"
        :scopes="scopes"
        :observe="scenario.plan.observe"
      />
      <details data-optimization-proof>
        <summary class="cursor-pointer">{{ t("optimization.proof") }}</summary>
        <dl class="grid gap-1 break-all">
          <template v-if="search.validation">
            <dt>{{ t("optimization.cohorts") }}</dt>
            <dd>
              {{
                t("optimization.replications", {
                  draws: scenario.plan.replications,
                  first: search.validationStart,
                  n: search.draft.validation,
                })
              }}
            </dd>
          </template>
          <dt>{{ t("optimization.problem") }}</dt>
          <dd class="font-mono">{{ search.problem }}</dd>
          <dt>{{ t("optimization.digest") }}</dt>
          <dd class="font-mono" data-proof-digest>{{ search.proof }}</dd>
          <dt>{{ t("optimization.solver") }}</dt>
          <dd>{{ search.solver.name }} · {{ search.solver.version }}</dd>
          <template v-for="field in fields" :key="field">
            <dt>{{ t("optimization." + field) }}</dt>
            <dd>{{ search.solver[field].join(", ") || "—" }}</dd>
          </template>
        </dl>
        <div class="overflow-x-auto">
          <UiTable>
            <caption class="text-start">
              {{
                t("optimization.rounds")
              }}
            </caption>
            <thead>
              <tr>
                <th
                  v-for="k in ['offset', 'tried', 'rejected', 'best']"
                  :key="k"
                  scope="col"
                >
                  {{ t("optimization." + k) }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in search.rounds" :key="row.start">
                <th scope="row">{{ row.start }}</th>
                <td>{{ row.ordinals.join(", ") }}</td>
                <td>{{ row.rejected.join(", ") || "—" }}</td>
                <td>{{ row.best ?? "—" }}</td>
              </tr>
            </tbody>
          </UiTable>
        </div>
      </details>
    </template>
  </section>
</template>

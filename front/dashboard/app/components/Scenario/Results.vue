<script setup lang="ts">
import type { ScenarioReport } from "~/utils/scenario";
const props = defineProps<{
  scenario: ScenarioReport;
  scopes: { value: string; label: string }[];
}>();
const { t, locale } = useI18n();
const scope = ref(props.scopes[0]?.value ?? "");
const metric = ref(props.scenario.plan.observe[0] ?? "");
const variant = ref(props.scenario.plan.variants[0]?.name ?? "reference");
const matches = (row: { node: string; metric: string }) =>
  row.node === scope.value && row.metric === metric.value;
const selected = (row: { node: string; metric: string; scenario: string }) =>
  matches(row) && row.scenario === variant.value;
const outcomes = computed(() => props.scenario.outcomes.filter(matches));
const risk = computed(() => props.scenario.risk.filter(matches));
const trajectory = computed(() =>
  props.scenario.trajectory.filter(selected).sort((a, b) => a.tick - b.tick),
);
const distribution = computed(() =>
  props.scenario.distribution
    .filter(selected)
    .sort((a, b) => a.lower - b.lower),
);
const sensitivity = computed(() => props.scenario.sensitivity.filter(selected));
const formatter = computed(
  () => new Intl.NumberFormat(locale.value, { maximumSignificantDigits: 6 }),
);
const percent = computed(
  () =>
    new Intl.NumberFormat(locale.value, {
      style: "percent",
      maximumFractionDigits: 2,
    }),
);
const number = (value: number) => formatter.value.format(value);
const endpoints = ["mean", "delta", "p05", "p50", "p95", "samples"] as const;
const series = computed(() => {
  const reference = new Map(
    props.scenario.trajectory
      .filter((row) => matches(row) && row.scenario === "reference")
      .map((row) => [row.tick, row.mean]),
  );
  return trajectory.value.flatMap((row) => {
    const category = String(row.tick);
    const baseline = reference.get(row.tick);
    return [
      ...(["mean", "p05", "p95"] as const).map((key) => ({
        category,
        group: t("scenario." + key),
        value: row[key],
      })),
      ...(baseline !== undefined && variant.value !== "reference"
        ? [{ category, group: t("scenario.baseline"), value: baseline }]
        : []),
    ];
  });
});
const histogram = computed(() =>
  distribution.value.map((row) => ({
    category: row.lower + " – " + row.upper,
    group: t("scenario.samples"),
    value: row.count,
  })),
);
const effects = computed(() =>
  sensitivity.value.map((row) => ({
    category: row.variable,
    group: t("scenario.effect"),
    value: row.effect,
  })),
);
</script>
<template>
  <div data-scenario-results class="grid min-w-0 gap-4">
    <div class="grid min-w-0 gap-3 sm:grid-cols-2">
      <UiSelect
        v-model="scope"
        :options="scopes"
        :label="t('scenario.scope')"
      />
      <UiSelect
        v-model="metric"
        :options="
          scenario.plan.observe.map((value) => ({ value, label: value }))
        "
        :label="t('scenario.metric')"
      />
    </div>
    <div class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("scenario.scenario_outcomes")
          }}
          ·
          {{
            metric
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ t("scenario.name") }}</th>
            <th v-for="column in endpoints" :key="column" scope="col">
              {{ t("scenario." + column) }}
            </th>
            <th scope="col">{{ t("scenario.semantics") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in outcomes" :key="row.scenario" class="tabular-nums">
            <th scope="row">{{ row.scenario }}</th>
            <td
              v-for="column in endpoints"
              :key="column"
              :title="String(row[column])"
            >
              {{ number(row[column]) }}
            </td>
            <td>{{ row.semantics }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <p class="text-sm text-muted">{{ t("scenario.quantiles") }}</p>
    <div v-if="risk.length" class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("scenario.scenario_risk")
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ t("scenario.name") }}</th>
            <th scope="col">{{ t("scenario.threshold") }}</th>
            <th scope="col">{{ t("scenario.probability") }}</th>
            <th scope="col">{{ t("scenario.risk") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in risk" :key="row.scenario" class="tabular-nums">
            <th scope="row">{{ row.scenario }}</th>
            <td>
              {{ row.metric }} {{ row.op === "le" ? "≤" : "≥" }}
              {{ number(row.threshold) }}
            </td>
            <td>{{ percent.format(row.probability) }}</td>
            <td>{{ percent.format(row.risk) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <p v-else class="text-sm text-muted">{{ t("scenario.noRisk") }}</p>
    <UiSelect
      v-model="variant"
      :label="t('scenario.inspect')"
      :options="
        outcomes.map((row) => ({ value: row.scenario, label: row.scenario }))
      "
    />
    <figure v-if="trajectory.length" class="grid min-w-0 gap-2">
      <figcaption class="ui-heading-section">
        {{ t("scenario.scenario_trajectory") }} · {{ variant }}
      </figcaption>
      <LazyScenarioChart
        v-if="trajectory.length > 1"
        kind="line"
        :title="t('scenario.scenario_trajectory')"
        :axis="t('scenario.tick')"
        :unit="metric"
        :points="series"
      />
      <details :open="trajectory.length === 1">
        <summary class="cursor-pointer">{{ t("scenario.values") }}</summary>
        <div class="max-h-64 overflow-auto">
          <UiTable>
            <caption class="text-start">
              {{
                metric
              }}
              ·
              {{
                variant
              }}
            </caption>
            <thead>
              <tr>
                <th
                  v-for="key in ['tick', 'mean', 'p05', 'p95']"
                  :key="key"
                  scope="col"
                >
                  {{ t("scenario." + key) }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in trajectory" :key="row.tick">
                <th scope="row">{{ row.tick }}</th>
                <td>{{ row.mean }}</td>
                <td>{{ row.p05 }}</td>
                <td>{{ row.p95 }}</td>
              </tr>
            </tbody>
          </UiTable>
        </div>
      </details>
    </figure>
    <div class="grid min-w-0 gap-4 lg:grid-cols-2">
      <figure v-if="histogram.length" class="grid min-w-0 content-start gap-2">
        <figcaption class="ui-heading-section">
          {{ t("scenario.scenario_distribution") }} · {{ variant }}
        </figcaption>
        <LazyScenarioChart
          kind="bar"
          :title="t('scenario.scenario_distribution')"
          :axis="metric"
          :unit="t('scenario.samples')"
          :points="histogram"
        />
        <ul class="text-ui-meta tabular-nums">
          <li v-for="bin in histogram" :key="bin.category">
            {{ bin.category }} · {{ t("scenario.frequency", { n: bin.value }) }}
          </li>
        </ul>
      </figure>
      <figure v-if="effects.length" class="grid min-w-0 content-start gap-2">
        <figcaption class="ui-heading-section">
          {{ t("scenario.scenario_sensitivity") }} · {{ variant }}
        </figcaption>
        <LazyScenarioChart
          kind="bar"
          :title="t('scenario.scenario_sensitivity')"
          :axis="t('scenario.variable')"
          :unit="t('scenario.effect')"
          :points="effects"
        />
        <p class="text-ui-meta text-muted">{{ t("scenario.effectHelp") }}</p>
        <ul class="text-ui-meta tabular-nums">
          <li v-for="effect in effects" :key="effect.category">
            {{ effect.category }} · {{ number(effect.value) }}
          </li>
        </ul>
      </figure>
    </div>
  </div>
</template>

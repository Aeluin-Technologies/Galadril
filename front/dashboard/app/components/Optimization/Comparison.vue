<script setup lang="ts">
import type { Search } from "~/utils/optimization";
const props = defineProps<{
  search: Search;
  scopes: { value: string; label: string }[];
  observe: string[];
}>();
const { t, locale } = useI18n();
const focus = ref(
  props.search.selected ?? props.search.candidates[0]?.id ?? "",
);
const metric = ref(props.observe[0] ?? "");
const formatter = computed(
  () => new Intl.NumberFormat(locale.value, { maximumSignificantDigits: 6 }),
);
const n = (x: number) => formatter.value.format(x);
const entries = (row: Record<string, number>) =>
  Object.entries(row)
    .map(([k, v]) => k + " = " + n(v))
    .join(" · ") || "—";
const series = computed(() => {
  const candidate = props.search.candidates.find((c) => c.id === focus.value);
  const byNode = (s: Search["baseline"] | undefined) =>
    new Map(
      s?.outcomes
        .filter((o) => o.metric === metric.value)
        .map((o) => [o.node, o.value]),
    );
  const baseline = byNode(props.search.baseline),
    policy = byNode(candidate);
  return props.scopes.flatMap((scope) => {
    const before = baseline.get(scope.value),
      after = policy.get(scope.value);
    return before == null || after == null
      ? []
      : [{ ...scope, before, after, delta: after - before }];
  });
});
const points = computed(() =>
  series.value.map((s) => ({
    category: s.label,
    group: metric.value,
    value: s.delta,
  })),
);
const comparison = computed(() => {
  const result = props.search.validation;
  const rows = [{ id: t("scenario.baseline"), score: props.search.baseline }];
  if (result && props.search.validationBaseline)
    rows.push(
      {
        id: t("optimization.holdoutReference"),
        score: props.search.validationBaseline,
      },
      { id: t("optimization.holdout") + " · " + result.id, score: result },
    );
  return rows;
});
</script>
<template>
  <div class="grid min-w-0 gap-4">
    <div v-if="search.candidates.length" class="overflow-x-auto">
      <UiTable data-solutions>
        <caption class="text-start">
          {{
            t("optimization.comparison")
          }}
        </caption>
        <thead>
          <tr>
            <th
              v-for="key in [
                'alternative',
                'valuesLabel',
                'cost',
                'objectives',
                'constraints',
                'utility',
                'gain',
                'state',
                'uncertainty',
                'probability',
              ]"
              :key="key"
              scope="col"
            >
              {{ t("optimization." + key) }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="c in search.candidates"
            :key="c.id"
            :data-candidate="c.id"
            class="tabular-nums"
          >
            <th scope="row">
              <UiButton variant="ghost" @click="focus = c.id">{{
                c.id
              }}</UiButton>
            </th>
            <td>{{ entries(c.values) }}</td>
            <td>{{ n(c.cost) }}</td>
            <td>{{ entries(c.objectives) }}</td>
            <td>{{ entries(c.constraints) }}</td>
            <td>{{ n(c.utility) }}</td>
            <td>{{ n(c.gain) }}</td>
            <td>
              {{
                c.feasible
                  ? t("optimization.feasible")
                  : c.violations.join(", ")
              }}
              {{
                search.frontier.includes(c.id) ? t("optimization.frontier") : ""
              }}
              {{ search.selected === c.id ? t("optimization.selected") : "" }}
            </td>
            <td>{{ entries(c.uncertainty) }}</td>
            <td>{{ entries(c.success) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <div class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("optimization.evidence")
          }}
        </caption>
        <thead>
          <tr>
            <th
              v-for="key in [
                'phase',
                'objectives',
                'constraints',
                'utility',
                'state',
                'uncertainty',
                'probability',
              ]"
              :key="key"
              scope="col"
            >
              {{ t("optimization." + key) }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="{ id, score } in comparison"
            :key="id"
            class="tabular-nums"
          >
            <th scope="row">{{ id }}</th>
            <td>{{ entries(score.objectives) }}</td>
            <td>{{ entries(score.constraints) }}</td>
            <td>{{ n(score.utility) }}</td>
            <td>
              {{
                score.feasible
                  ? t("optimization.feasible")
                  : score.violations.join(", ")
              }}
            </td>
            <td>{{ entries(score.uncertainty) }}</td>
            <td>{{ entries(score.success) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <p v-if="search.validation">
      {{
        t("optimization.confirmation", {
          id: search.validation.id,
          n: search.draft.validation,
          gain: n(search.validation.gain),
        })
      }}
    </p>
    <OptimizationFrontier :search="search" />
    <template v-if="search.candidates.length">
      <h4 class="ui-heading-section">{{ t("optimization.scales") }}</h4>
      <div class="grid gap-2 sm:grid-cols-2">
        <UiSelect
          v-model="focus"
          :options="
            search.candidates.map((c) => ({ value: c.id, label: c.id }))
          "
          :label="t('optimization.alternative')"
        />
        <UiSelect
          v-model="metric"
          :options="observe.map((value) => ({ value, label: value }))"
          :label="t('optimization.metric')"
        />
      </div>
      <LazyScenarioChart
        v-if="points.length && points.length <= 12"
        kind="bar"
        :title="t('optimization.delta')"
        :axis="t('scenario.scope')"
        :unit="metric"
        :points="points"
      />
      <div class="overflow-x-auto">
        <UiTable>
          <caption class="text-start">
            {{
              t("optimization.delta")
            }}
            ·
            {{
              metric
            }}
          </caption>
          <thead>
            <tr>
              <th scope="col">{{ t("scenario.scope") }}</th>
              <th scope="col">{{ t("scenario.baseline") }}</th>
              <th scope="col">{{ focus }}</th>
              <th scope="col">{{ t("scenario.delta") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in series" :key="s.value" class="tabular-nums">
              <th scope="row" :title="s.value">{{ s.label }}</th>
              <td>{{ n(s.before) }}</td>
              <td>{{ n(s.after) }}</td>
              <td>{{ n(s.delta) }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </template>
  </div>
</template>

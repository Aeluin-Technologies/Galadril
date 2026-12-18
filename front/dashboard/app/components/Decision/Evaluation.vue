<script setup lang="ts">
import type { Evaluation } from "~/utils/decision";
const props = defineProps<{
  evaluation: Evaluation;
  labels: ReadonlyMap<string, string>;
  historical?: boolean;
}>();
const { t, locale } = useI18n();
const n = (x: number | null) =>
  x === null
    ? "—"
    : new Intl.NumberFormat(locale.value, {
        maximumSignificantDigits: 5,
      }).format(x);
const percent = (x: number) =>
  new Intl.NumberFormat(locale.value, {
    style: "percent",
    maximumFractionDigits: 2,
  }).format(x);
const scope = ref("");
const scores = computed(() =>
  props.evaluation.predictions.filter(
    (p) => !scope.value || p.node === scope.value,
  ),
);
const calibration = computed(() =>
  scores.value.flatMap((p) =>
    p.calibration
      ? [{ ...p.calibration, node: p.node, arm: p.arm, count: p.count }]
      : [],
  ),
);
const effects = computed(() =>
  props.evaluation.effects.filter(
    (p) => !scope.value || p.node === scope.value,
  ),
);
const options = computed(() => [
  { value: "", label: t("decision.all") },
  ...Array.from(new Set(props.evaluation.predictions.map((p) => p.node))).map(
    (value) => ({ value, label: props.labels.get(value) ?? value }),
  ),
]);
</script>
<template>
  <section
    :data-decision-evaluation="historical ? undefined : true"
    :data-stage="evaluation.stage"
    :data-review="evaluation.review"
    class="grid min-w-0 gap-3 tabular-nums"
  >
    <h4 class="ui-heading-section">
      {{ t("decision." + evaluation.stage) }} ·
      {{ t("decision." + evaluation.status) }}
    </h4>
    <p>
      {{
        t("decision.counts", {
          n: evaluation.count,
          m: evaluation.missing,
          l: evaluation.late,
        })
      }}
    </p>
    <UiAlert
      v-if="evaluation.reasons.length"
      tone="warning"
      :title="t('decision.abstained')"
      >{{ evaluation.reasons.join(" · ") }}</UiAlert
    >
    <p v-if="evaluation.failures.length">
      <strong>{{ t("decision.failures") }}</strong> ·
      {{ evaluation.failures.join(" · ") }}
    </p>
    <div class="grid grid-cols-2 gap-3 bg-layer p-3 md:grid-cols-3">
      <div>
        <p>{{ t("decision.effect") }}</p>
        <strong data-decision-effect>{{ n(evaluation.effect) }}</strong>
      </div>
      <div>
        <p>{{ t("decision.se") }}</p>
        <strong>{{ n(evaluation.se) }}</strong>
      </div>
      <div>
        <p>{{ t("decision.voi") }}</p>
        <strong>{{ n(evaluation.voi) }}</strong>
      </div>
    </div>
    <p class="text-sm">{{ t("decision.interpret") }}</p>
    <div v-if="evaluation.experiment" class="grid gap-1">
      <strong
        >{{ t("decision.experiment") }} ·
        {{ t("decision." + evaluation.experiment.design) }}</strong
      >
      <p>
        {{
          t("decision.floor", {
            n: evaluation.experiment.minimum,
            p: percent(evaluation.experiment.propensity),
          })
        }}
      </p>
      <p>{{ evaluation.experiment.assumptions.join(" · ") }}</p>
      <p>{{ evaluation.experiment.gaps.join(" · ") }}</p>
    </div>
    <template v-if="evaluation.stage === 'validation'">
      <p>{{ t("decision.mechanism") }} · {{ n(evaluation.mechanismGain) }}</p>
      <p>
        <strong>{{ t("decision." + evaluation.review) }}</strong>
      </p>
      <p>
        {{
          t("decision.gains", {
            mae: n(evaluation.maeGain),
            brier: n(evaluation.brierGain),
          })
        }}
      </p>
    </template>
    <div v-if="evaluation.policies.length" class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("decision.policies")
          }}
        </caption>
        <thead>
          <tr>
            <th
              v-for="k in ['policy', 'utility', 'gain', 'se', 'regret']"
              :key="k"
              scope="col"
            >
              {{ t("decision." + k) }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="p in evaluation.policies"
            :key="p.name"
            :data-decision-policy="p.name"
          >
            <th scope="row">
              {{
                ["chosen", "reference", "contextual"].includes(p.name)
                  ? t("decision." + p.name)
                  : p.name
              }}
            </th>
            <td>{{ n(p.value) }}</td>
            <td>{{ n(p.gain) }}</td>
            <td>{{ n(p.se) }}</td>
            <td>{{ n(p.regret) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <UiSelect
      v-if="options.length > 2"
      v-model="scope"
      :label="t('decision.filter')"
      :options="options"
    />
    <div v-if="scores.length" class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("decision.errors")
          }}
        </caption>
        <thead>
          <tr>
            <th
              v-for="k in [
                'scope',
                'arm',
                'n',
                'prediction',
                'mean',
                'bias',
                'mae',
                'rmse',
                'frequency',
              ]"
              :key="k"
              scope="col"
            >
              {{ t("decision." + k) }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in scores" :key="p.node + p.arm">
            <th scope="row">{{ labels.get(p.node) }}</th>
            <td>{{ t("decision." + p.arm) }}</td>
            <td>{{ p.count }}</td>
            <td>{{ n(p.forecast) }}</td>
            <td>{{ n(p.mean) }}</td>
            <td>{{ n(p.bias) }}</td>
            <td>{{ n(p.mae) }}</td>
            <td>{{ n(p.rmse) }}</td>
            <td>{{ percent(p.frequency) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <div v-if="calibration.length" class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("decision.calibration")
          }}
        </caption>
        <thead>
          <tr>
            <th
              v-for="k in [
                'scope',
                'arm',
                'n',
                'probability',
                'frequency',
                'interval',
                'brier',
                'drift',
              ]"
              :key="k"
              scope="col"
            >
              {{ t("decision." + k) }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="p in calibration"
            :key="p.node + p.arm"
            data-decision-calibration
            :data-drift="String(p.drift)"
          >
            <th scope="row">{{ labels.get(p.node) }}</th>
            <td>{{ t("decision." + p.arm) }}</td>
            <td>{{ p.count }}</td>
            <td>{{ percent(p.forecast) }}</td>
            <td>{{ percent(p.frequency) }}</td>
            <td>{{ percent(p.lower) }} – {{ percent(p.upper) }}</td>
            <td>{{ n(p.brier) }}</td>
            <td>{{ t(p.drift ? "decision.outside" : "decision.inside") }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <p v-else>{{ t("decision.noCalibration") }}</p>
    <div v-if="effects.length" class="overflow-x-auto">
      <UiTable>
        <caption class="text-start">
          {{
            t("decision.byContext")
          }}
        </caption>
        <thead>
          <tr>
            <th
              v-for="k in [
                'scope',
                'context',
                'n',
                'chosen',
                'reference',
                'effect',
                'se',
                'gain',
                'preferred',
              ]"
              :key="k"
              scope="col"
            >
              {{ t("decision." + k) }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="p in effects" :key="p.node + p.context">
            <th scope="row">{{ labels.get(p.node) }}</th>
            <td>{{ p.context }}</td>
            <td>{{ p.count }}</td>
            <td>{{ n(p.chosen) }}</td>
            <td>{{ n(p.reference) }}</td>
            <td>{{ n(p.effect) }}</td>
            <td>{{ n(p.se) }}</td>
            <td>{{ n(p.gain) }}</td>
            <td>{{ t("decision." + p.preferred) }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>
    <p v-if="evaluation.revisions.length">
      {{ t("decision.revisions") }} · {{ evaluation.revisions.join(" · ") }}
    </p>
    <details>
      <summary class="cursor-pointer">
        {{ evaluation.method }} · {{ evaluation.version }}
      </summary>
      <dl>
        <template v-for="item in evaluation.contract" :key="item.key"
          ><dt>{{ t("decision." + item.key) }}</dt>
          <dd class="break-words">
            {{ item.values.join(", ") || "—" }}
          </dd></template
        >
      </dl>
    </details>
  </section>
</template>

<script setup lang="ts">
import type { Search } from "~/utils/optimization";
import type { PartitionReport } from "~/utils/partition";
const props = defineProps<{
  report: PartitionReport;
  search: Search;
  scopes: { value: string; label: string }[];
  pipeline: string;
  step: string;
  revision?: string | null;
  group?: string;
  pattern?: string;
}>();
const emit = defineEmits<{ received: [result: PartitionReport]; denied: [] }>();
const { t, locale } = useI18n();
const memory = computed(() => props.report.decision);
const labels = computed(
  () => new Map(props.scopes.map((item) => [item.value, item.label])),
);
const timestamp = (at: number) => new Date(at).toISOString();
const percent = (value: number | null) =>
  value === null
    ? "—"
    : new Intl.NumberFormat(locale.value, {
        style: "percent",
        maximumFractionDigits: 2,
      }).format(value);
const pinned = (run: string) => ({
  path: "/analytics",
  query: { pipeline: props.pipeline, step: props.step, run },
});
const revisionData = computed(
  () => memory.value?.revision ?? memory.value?.evaluation?.proposal,
);
const canRecord = computed(() =>
  memory.value
    ? memory.value.phase !== "evaluated" &&
      memory.value.sequence < 32 &&
      memory.value.samples.length < 128
    : !!props.search.selected,
);
</script>
<template>
  <section
    data-decision-explorer
    :data-phase="memory?.phase ?? 'none'"
    :data-sequence="memory?.sequence ?? 0"
    class="grid min-w-0 gap-4 border-t border-layer-border pt-4"
  >
    <header>
      <h3 class="ui-heading-section">{{ t("decision.title") }}</h3>
      <p>{{ t("decision.isolated") }}</p>
    </header>
    <dl class="grid gap-3 bg-layer p-3 md:grid-cols-3">
      <div>
        <dt>{{ t("decision.recommended") }}</dt>
        <dd class="font-mono">{{ search.selected ?? "—" }}</dd>
      </div>
      <div>
        <dt>{{ t("decision.approved") }}</dt>
        <dd>{{ memory?.approved?.candidate ?? "—" }}</dd>
      </div>
      <div>
        <dt>{{ t("decision.executed") }}</dt>
        <dd>{{ percent(memory?.execution?.fraction ?? null) }}</dd>
      </div>
    </dl>
    <template v-if="memory">
      <div role="status">
        {{ t("decision.sequence", { n: memory.sequence }) }} ·
        {{ t("decision." + memory.phase) }} ·
        <NuxtLink class="underline" :to="pinned(report.run)">{{
          t("decision.pin")
        }}</NuxtLink>
      </div>
      <div class="grid gap-2 text-sm">
        <p class="break-words">
          {{ memory.protocol.population }} · {{ memory.protocol.indicator }}
          {{ memory.protocol.objective === "min" ? "≤" : "≥" }}
          <strong data-decision-threshold>{{
            memory.protocol.threshold
          }}</strong>
          · {{ t("decision." + memory.protocol.design) }}
        </p>
        <p>
          {{
            t("decision.duration", {
              h: memory.protocol.horizon,
              g: memory.protocol.grace,
              w: memory.protocol.cost,
            })
          }}
        </p>
        <p v-if="memory.approved" class="break-words">
          {{ t("decision.reason") }} · {{ memory.approved.reason }}
        </p>
        <p v-if="memory.execution" class="break-words">
          {{ t("decision.receipt") }} · {{ memory.execution.receipt }}
        </p>
      </div>
      <DecisionEvaluation
        v-if="memory.evaluation"
        :evaluation="memory.evaluation"
        :labels="labels"
      />
      <details v-if="memory.learning && memory.phase === 'evaluated'">
        <summary class="cursor-pointer">{{ t("decision.training") }}</summary>
        <DecisionEvaluation
          :evaluation="memory.learning"
          :labels="labels"
          historical
        />
      </details>
      <details v-if="revisionData" open>
        <summary class="cursor-pointer">
          {{ t(memory.revision ? "decision.frozen" : "decision.draft") }}
        </summary>
        <p>{{ t("decision.reviewOnly") }}</p>
        <div class="overflow-x-auto">
          <UiTable>
            <caption class="text-start">
              {{
                t("decision.policy")
              }}
            </caption>
            <thead>
              <tr>
                <th
                  v-for="k in ['scope', 'context', 'arm', 'effect']"
                  :key="k"
                  scope="col"
                >
                  {{ t("decision." + k) }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in revisionData.rules" :key="r.node + r.context">
                <th scope="row">{{ labels.get(r.node) }}</th>
                <td>{{ r.context }}</td>
                <td>{{ t("decision." + r.arm) }}</td>
                <td>{{ r.effect ?? "—" }}</td>
              </tr>
            </tbody>
          </UiTable>
          <UiTable v-if="revisionData.corrections.length">
            <caption class="text-start">
              {{
                t("decision.corrections")
              }}
            </caption>
            <thead>
              <tr>
                <th
                  v-for="k in ['scope', 'arm', 'mean', 'probability']"
                  :key="k"
                  scope="col"
                >
                  {{ t("decision." + k) }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in revisionData.corrections" :key="r.node + r.arm">
                <th scope="row">{{ labels.get(r.node) }}</th>
                <td>{{ t("decision." + r.arm) }}</td>
                <td>{{ r.mean }}</td>
                <td>{{ percent(r.probability) }}</td>
              </tr>
            </tbody>
          </UiTable>
        </div>
        <template v-if="memory.proposal">
          <p>{{ t("decision.transfer") }}</p>
          <pre class="max-h-80 overflow-auto bg-layer p-3 text-ui-meta">{{
            memory.proposal
          }}</pre>
        </template>
      </details>
    </template>
    <details data-decision-evidence>
      <summary class="cursor-pointer ui-heading-section">
        {{ t("decision.evidence") }}
      </summary>
      <div class="grid gap-3 pt-3">
        <dl class="grid gap-1 break-all">
          <dt>{{ t("decision.origin") }}</dt>
          <dd>
            <NuxtLink
              class="font-mono underline"
              :to="pinned(memory?.origin ?? report.run)"
              >{{ memory?.origin ?? report.run }}</NuxtLink
            >
          </dd>
          <dt>{{ t("optimization.problem") }}</dt>
          <dd class="font-mono">{{ search.problem }}</dd>
          <dt>{{ t("optimization.digest") }}</dt>
          <dd data-decision-proof class="font-mono">{{ search.proof }}</dd>
          <template v-if="memory?.study">
            <dt>{{ t("study.entity") }}</dt>
            <dd class="font-mono">{{ memory.study.entity }}</dd>
            <dt>{{ t("study.pin") }}</dt>
            <dd class="font-mono">{{ memory.study.run }}</dd>
            <dt>{{ t("decision.graph") }}</dt>
            <dd class="font-mono">{{ memory.study.graph }}</dd>
            <dt>{{ t("decision.studyDigest") }}</dt>
            <dd class="font-mono" data-study-digest>
              {{ memory.study.digest }}
            </dd>
            <dt>{{ t("study.title") }}</dt>
            <dd>
              <NuxtLink class="underline" to="/analytics">{{
                t("decision.openStudy")
              }}</NuxtLink>
            </dd>
          </template>
          <dt>{{ t("scenario.reference") }}</dt>
          <dd class="font-mono">{{ report.scenario?.reference }}</dd>
        </dl>
        <template v-if="memory">
          <p>
            {{ memory.protocol.method }} · {{ memory.protocol.version }} ·
            {{ memory.protocol.assumptions.join(", ") }}
          </p>
          <ul>
            <li v-for="n in memory.protocol.nodes" :key="n" class="break-all">
              {{ labels.get(n) }} · {{ n }}
            </li>
          </ul>
          <ol class="grid gap-3">
            <li
              v-for="(h, i) in memory.history"
              :key="h.request"
              class="grid gap-1 break-all border-t border-layer-border pt-2"
            >
              <strong
                >{{ i + 1 }} · {{ t("decision." + h.kind) }} ·
                {{ timestamp(h.at) }}</strong
              >
              <span
                >{{ t("decision." + h.source) }} · {{ h.count }} ·
                {{ h.request }}</span
              >
              <span class="font-mono">{{ h.digest }}</span>
              <NuxtLink class="underline" :to="pinned(h.run)"
                >{{ t("decision.parent") }} · {{ h.run }}</NuxtLink
              >
            </li>
          </ol>
          <div class="overflow-x-auto">
            <UiTable v-if="memory.forecasts.length">
              <caption class="text-start">
                {{
                  t("decision.forecasts")
                }}
              </caption>
              <thead>
                <tr>
                  <th
                    v-for="k in [
                      'scope',
                      'candidate',
                      'source',
                      'mean',
                      'probability',
                      'cost',
                    ]"
                    :key="k"
                    scope="col"
                  >
                    {{ t("decision." + k) }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="f in memory.forecasts" :key="f.node + f.candidate">
                  <th scope="row">{{ labels.get(f.node) }}</th>
                  <td>{{ f.candidate }}</td>
                  <td>{{ t("decision." + f.origin) }}</td>
                  <td>{{ f.mean }}</td>
                  <td>{{ percent(f.probability) }}</td>
                  <td>{{ f.cost }}</td>
                </tr>
              </tbody>
            </UiTable>
            <UiTable v-if="memory.samples.length">
              <caption class="text-start">
                {{
                  t("decision.samples")
                }}
              </caption>
              <thead>
                <tr>
                  <th
                    v-for="k in [
                      'unit',
                      'scope',
                      'context',
                      'arm',
                      'at',
                      'value',
                      'propensity',
                    ]"
                    :key="k"
                    scope="col"
                  >
                    {{ t("decision." + k) }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="s in memory.samples" :key="s.unit">
                  <th scope="row">{{ s.unit }}</th>
                  <td>{{ labels.get(s.node) }}</td>
                  <td>{{ s.context }}</td>
                  <td>{{ t("decision." + s.arm) }}</td>
                  <td>
                    {{ timestamp(s.at) }} {{ s.late ? t("decision.late") : "" }}
                  </td>
                  <td>{{ s.value ?? t("decision.missing") }}</td>
                  <td>{{ percent(s.propensity) }}</td>
                </tr>
              </tbody>
            </UiTable>
          </div>
        </template>
      </div>
    </details>
    <DecisionEvaluation
      v-if="memory?.phase === 'frozen' && memory.learning"
      :evaluation="memory.learning"
      :labels="labels"
      historical
    />
    <DecisionEntry
      v-if="canRecord && revision && report.revision === revision"
      :report="report"
      :search="search"
      :decision="memory"
      :scopes="scopes"
      :pipeline="pipeline"
      :step="step"
      :revision="revision"
      :pattern="pattern"
      :group="group"
      @received="emit('received', $event)"
      @denied="emit('denied')"
    />
    <p v-else-if="!memory">{{ t("decision.unavailable") }}</p>
  </section>
</template>

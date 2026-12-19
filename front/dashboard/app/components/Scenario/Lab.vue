<script setup lang="ts">
import { scenarioControl, type ScenarioReport } from "~/utils/scenario";
import type { PartitionReport } from "~/utils/partition";

const props = defineProps<{
  pipeline: string;
  step: string;
  revision?: string | null;
  group?: string;
  pattern?: string;
  report: PartitionReport;
  scenario: ScenarioReport;
}>();
const emit = defineEmits<{ received: [result: PartitionReport]; denied: [] }>();
const { t } = useI18n();
const plan = computed(() => props.scenario.plan);
const scopes = computed(() =>
  props.report.nodes
    .filter((node) => props.scenario.scopes.includes(node.key))
    .map((node) => ({
      value: node.key,
      label: [
        t("scenario.depth", { n: node.depth }),
        node.label || t("pipeline.partition.root"),
        node.key.slice(0, 8),
      ].join(" · "),
    })),
);
const initial = () =>
  plan.value.variants.map((variant) => ({
    ...variant,
    changes: variant.changes.map((change) => ({ ...change })),
  }));
const variants = ref(initial());
const control = computed(() => {
  try {
    return scenarioControl(
      plan.value,
      variants.value,
      scopes.value.length,
      props.scenario.work,
    );
  } catch {
    return null;
  }
});
</script>
<template>
  <section
    data-scenario-lab
    :data-run="report.run"
    class="grid min-w-0 gap-4 border-t border-layer-border pt-4"
  >
    <header class="grid gap-1">
      <h3 class="ui-heading-section">{{ t("scenario.title") }}</h3>
      <p class="text-sm">{{ t("scenario.intro") }}</p>
      <p class="text-ui-meta text-muted">
        {{
          t("scenario.planInfo", {
            horizon: plan.horizon,
            replications: plan.replications,
            seed: plan.seed,
            budget: plan.budget,
          })
        }}
      </p>
      <NuxtLink
        class="break-all underline"
        :to="{ path: '/analytics', query: { pipeline, step, run: report.run } }"
        >{{ t("scenario.pin") }} · {{ report.run }}</NuxtLink
      >
    </header>
    <details>
      <summary class="cursor-pointer">{{ t("scenario.methods") }}</summary>
      <p class="break-all">
        {{ t("scenario.reference") }} · {{ scenario.reference }}
      </p>
      <p
        v-for="variable in plan.variables.filter((v) => v.spread > 0)"
        :key="variable.name"
      >
        {{ t("scenario.spread", { name: variable.name, n: variable.spread }) }}
      </p>
      <p v-for="stage in plan.stages" :key="stage.id">
        {{ stage.id }} · {{ stage.method }} · {{ stage.version }}
      </p>
      <div
        v-for="(method, index) in scenario.methods"
        :key="index"
        class="mt-2 break-words"
      >
        <p>{{ method.name }} · {{ method.version }} · {{ method.semantics }}</p>
        <p v-if="method.assumptions.length">
          {{ t("scenario.assumptions") }} · {{ method.assumptions.join(", ") }}
        </p>
        <p v-if="method.uncertainty.length">
          {{ t("scenario.uncertainty") }} · {{ method.uncertainty.join(", ") }}
        </p>
      </div>
    </details>
    <LazyDecisionExplorer
      v-if="scenario.optimization"
      :key="'decision-' + report.run"
      :search="scenario.optimization"
      :report="report"
      :scopes="scopes"
      :pipeline="pipeline"
      :step="step"
      :revision="revision"
      :group="group"
      :pattern="pattern"
      @received="emit('received', $event)"
      @denied="emit('denied')"
    />
    <OptimizationStudio
      :key="report.run"
      :scenario="scenario"
      :scopes="scopes"
    />
    <ScenarioResults :scenario="scenario" :scopes="scopes" />
    <ScenarioSave
      :pipeline="pipeline"
      :step="step"
      :report="report"
      :tables="scenario.tables"
      @denied="emit('denied')"
    />
    <PipelinePartitionRun
      v-if="!report.decision && revision && report.revision === revision"
      :pipeline="pipeline"
      :step="step"
      :revision="revision"
      :pattern="pattern"
      :group="group"
      :report="report"
      :scenario="control"
      replay-only
      @received="emit('received', $event)"
      @denied="emit('denied')"
    >
      <p class="text-sm">{{ t("scenario.help", { n: plan.horizon }) }}</p>
      <ScenarioEditor v-model="variants" :plan="plan" :scopes="scopes" />
      <p v-if="!control" role="status">{{ t("scenario.invalid") }}</p>
      <UiButton variant="ghost" @click="variants = initial()">{{
        t("scenario.reset")
      }}</UiButton>
    </PipelinePartitionRun>
    <p v-else-if="!report.decision">{{ t("scenario.stale") }}</p>
  </section>
</template>

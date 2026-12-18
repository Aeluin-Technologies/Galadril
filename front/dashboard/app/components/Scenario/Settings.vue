<script setup lang="ts">
import { encodeProblem, type ProblemDraft } from "~/utils/optimization";
import { json, type NodeConfig } from "~/utils/pipeline";
import {
  parseScenarioPlan,
  scenarioControl,
  type ScenarioVariant,
} from "~/utils/scenario";
import { parseObject } from "../../../shared/records";

const props = defineProps<{ feature?: string }>();
const config = defineModel<NodeConfig>({ required: true });
const { t } = useI18n();
const persisted = computed(
  () => JSON.stringify(config.value.params?.scenario, null, 2) ?? "",
);
const draft = ref(persisted.value);
watch(persisted, (value) => {
  draft.value = value;
});
const starter = () => {
  if (!props.feature) return;
  draft.value = JSON.stringify(
    {
      version: 1,
      seed: 7,
      horizon: 4,
      replications: 32,
      budget: 8192,
      workers: 2,
      variables: [
        {
          name: "reading",
          field: props.feature,
          mutable: true,
          min: -100,
          max: 100,
        },
        { name: "total", value: 0 },
      ],
      stages: [
        {
          id: "accumulate",
          method: "linear",
          version: "1",
          inputs: { reading: "reading", total: "total" },
          outputs: { result: "total" },
          options: { weights: { reading: 1, total: 1 }, noise: 0.2 },
        },
      ],
      observe: ["total"],
      target: { variable: "total", op: "le", threshold: 10 },
      variants: [
        {
          name: "stress",
          changes: [{ variable: "reading", value: 3, at: 1, until: 4 }],
        },
      ],
    },
    null,
    2,
  );
};
const parsed = computed(() => {
  try {
    const source = parseObject(draft.value);
    if (json(source)) return { source, plan: parseScenarioPlan(source) };
  } catch {
    return undefined;
  }
  return undefined;
});
const optimization = ref<ProblemDraft | null>(null);
const variants = ref<ScenarioVariant[]>([]);
watch(
  parsed,
  (value) => {
    optimization.value = value?.plan.optimization ?? null;
    variants.value =
      value?.plan.variants.map((variant) => ({
        ...variant,
        changes: variant.changes.map((change) => ({ ...change })),
      })) ?? [];
  },
  { immediate: true },
);
const proposal = computed(() => {
  const current = parsed.value;
  if (!current) return;
  try {
    const source = { ...current.source };
    delete source.optimization;
    return {
      ...source,
      ...(optimization.value
        ? { optimization: encodeProblem(optimization.value, current.plan) }
        : {}),
      ...scenarioControl(current.plan, variants.value),
    };
  } catch {
    return undefined;
  }
});
const applied = computed(
  () =>
    !!persisted.value &&
    JSON.stringify(proposal.value, null, 2) === persisted.value,
);
const update = (remove: boolean) => {
  const params = { ...config.value.params };
  if (remove) delete params.scenario;
  else if (proposal.value) params.scenario = proposal.value;
  else return;
  config.value = { ...config.value, ontology_required: true, params };
};
</script>
<template>
  <details>
    <summary class="cursor-pointer">
      <span>{{ t("scenario.configure") }}</span> ·
      <span>{{ t("optimization.title") }}</span>
    </summary>
    <div class="mt-3 grid min-w-0 gap-3">
      <p class="text-sm">{{ t("scenario.configureHelp") }}</p>
      <UiButton
        v-if="!draft"
        :disabled="!feature"
        variant="secondary"
        @click="starter"
        >{{ t("scenario.starter") }}</UiButton
      >
      <details>
        <summary class="cursor-pointer">{{ t("scenario.advanced") }}</summary>
        <UiTextarea v-model="draft" rows="18" :label="t('scenario.advanced')" />
      </details>
      <template v-if="parsed">
        <p>{{ t("scenario.help", { n: parsed.plan.horizon }) }}</p>
        <OptimizationSettings v-model="optimization" :plan="parsed.plan" />
        <ScenarioEditor v-model="variants" :plan="parsed.plan" />
      </template>
      <UiAlert v-if="draft && !proposal" tone="danger">{{
        t(parsed ? "scenario.invalid" : "scenario.invalidPlan")
      }}</UiAlert>
      <p v-if="applied" role="status">{{ t("scenario.applied") }}</p>
      <UiButton :disabled="!proposal || applied" @click="update(false)">{{
        t("scenario.apply")
      }}</UiButton>
      <UiButton v-if="persisted" variant="ghost" @click="update(true)">{{
        t("scenario.removePlan")
      }}</UiButton>
    </div>
  </details>
</template>

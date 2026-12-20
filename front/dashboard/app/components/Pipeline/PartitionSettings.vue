<script setup lang="ts">
import {
  discoveryDefaults,
  type ProcessTemplate,
} from "~/utils/analytics/process";
import type { Json, NodeConfig } from "~/utils/pipeline";
import type { GolSymbol } from "~/types/ontology";
import { settings } from "~/utils/partition";

defineProps<{
  canInvestigate: boolean;
  pipeline: string;
  step: string;
  revision?: string | null;
  sourceId?: string;
  pattern?: string;
  group?: string;
}>();
const config = defineModel<NodeConfig>({ required: true });
const { t } = useI18n();
const setParams = (params: Record<string, Json>) => {
  config.value = {
    ...config.value,
    ontology_required: true,
    params: { ...config.value.params, ...params },
  };
};
const plan = computed({
  get: () => settings(config.value.params?.partition),
  set: (value: Record<string, Json>) => setParams({ partition: value }),
});
const axes = computed(() =>
  Array.isArray(plan.value.axes) ? plan.value.axes.map(settings) : [],
);
const policy = computed(() => settings(plan.value.policy));
const overrides = computed(
  () => Object.keys(settings(plan.value.overrides)).length,
);
const update = (change: Record<string, Json>) => {
  plan.value = { ...plan.value, ...change };
};
const incompatible = computed(
  () =>
    !!plan.value.crossed ||
    !!plan.value.forecast ||
    Object.entries(policy.value).some(
      ([key, value]) => key !== "min_samples" && value != null,
    ),
);
const investigate = (enabled: boolean | undefined) => {
  const params = { ...config.value.params };
  if (enabled) params.investigate = true;
  else delete params.investigate;
  config.value = { ...config.value, params };
};
const schedule = (enabled: boolean | undefined) => {
  if (enabled) {
    setParams({ trigger: "cron", cron: "" });
    return;
  }
  const params = { ...config.value.params };
  delete params.trigger;
  delete params.cron;
  config.value = { ...config.value, params };
};
const toggleDiscovery = (enabled: boolean | undefined) => {
  if (enabled)
    update({
      discovery: {
        series: "",
        parameters: {},
        alpha: 0.05,
        max_axes: 2,
        max_depth: 2,
      },
      overrides: {},
    });
  else {
    const next = { ...plan.value };
    delete next.discovery;
    const params = { ...config.value.params };
    delete params.investigate;
    if (params.trigger === "cron") {
      delete params.trigger;
      delete params.cron;
    }
    config.value = {
      ...config.value,
      params: { ...params, partition: { ...next, overrides: {} } },
    };
  }
};
const forecast = computed(() => settings(plan.value.forecast));
const toggleForecast = (enabled: boolean | undefined) => {
  if (enabled) update({ forecast: { tick: "", step: 1, horizon: 1 } });
  else
    plan.value = Object.fromEntries(
      Object.entries(plan.value).filter(([key]) => key !== "forecast"),
    );
};
const setAxes = (value: Record<string, Json>[]) =>
  update({
    axes: value,
    overrides: {},
    ...(value.length < 2 && plan.value.crossed ? { crossed: false } : {}),
  });
const axisChange = (
  index: number,
  change: Record<string, Json>,
  reset = false,
) => {
  setAxes(
    axes.value.map((axis, i) =>
      i === index ? (reset ? change : { ...axis, ...change }) : axis,
    ),
  );
};
const kinds = ["category", "relation", "hierarchy", "time", "grid", "h3"];
const numeric = (
  key: string,
  value: string | number | undefined,
  adaptive = false,
) => {
  const next = Object.fromEntries(
    Object.entries(adaptive ? policy.value : plan.value).filter(
      ([name]) => name !== key,
    ),
  );
  if (value !== "" && value !== undefined) next[key] = Number(value);
  plan.value = adaptive ? { ...plan.value, policy: next } : next;
};
const ontology = useOntologyCatalog();
const symbols = shallowRef<GolSymbol[]>([]);
const ontologyId = ref("");
const failed = ref(false);
let request = 0;
const clear = () => {
  request++;
  ontology.cancel();
  symbols.value = [];
  failed.value = false;
};
watch(ontologyId, clear);
onDeactivated(clear);
onMounted(() => window.addEventListener("pengolo-access-invalidated", clear));
onBeforeUnmount(() => {
  clear();
  window.removeEventListener("pengolo-access-invalidated", clear);
});
const load = async () => {
  clear();
  const ticket = request;
  try {
    const result = await ontology.symbols(ontologyId.value);
    if (ticket === request) symbols.value = result.symbols;
  } catch {
    if (ticket === request) failed.value = true;
  }
};
const selector = computed(() =>
  String(config.value.params?.gol_symbol_key ?? ""),
);
const properties = computed(
  () =>
    symbols.value.find((symbol) => symbol.key === selector.value)?.properties ??
    [],
);
const features = ref(
  Array.isArray(plan.value.features) ? plan.value.features.join(", ") : "",
);
const chooseFeatures = (value: string | undefined) => {
  features.value = value ?? "";
  update({
    features: features.value
      .split(",")
      .map((key) => key.trim())
      .filter(Boolean),
    overrides: {},
  });
};
const propose = (template: ProcessTemplate) => {
  const ordered = template.roles.map((item) => item.field);
  features.value = ordered.join(", ");
  const previous = settings(plan.value.discovery);
  config.value = {
    ...config.value,
    model: template.method,
    ontology_required: true,
    params: {
      ...config.value.params,
      partition: {
        ...plan.value,
        version: template.version,
        features: ordered,
        overrides: {},
        discovery: {
          max_axes: 1,
          max_depth: 2,
          alpha: 0.05,
          ...previous,
          series: "",
          parameters: discoveryDefaults(template),
        },
      },
    },
  };
};
</script>
<template>
  <div class="grid min-w-0 gap-3">
    <h3 class="ui-heading-section">{{ $t("pipeline.partition.title") }}</h3>
    <PipelineProcessTemplates v-if="!incompatible" @apply="propose" />
    <UiInput
      v-model="config.model"
      required
      :label="$t('pipeline.partition.model')"
    />
    <UiInput
      :model-value="String(plan.version ?? '')"
      required
      :label="$t('pipeline.partition.version')"
      @update:model-value="update({ version: $event ?? '' })"
    />
    <UiInput v-model="ontologyId" :label="$t('pipeline.partition.ontology')" />
    <UiButton :disabled="!ontologyId" variant="secondary" :action="load">{{
      $t("pipeline.partition.lookup")
    }}</UiButton>
    <UiAlert v-if="failed" tone="danger">{{
      $t("pipeline.partition.failed")
    }}</UiAlert>
    <UiSelect
      v-if="symbols.length"
      :model-value="selector"
      :label="$t('pipeline.partition.symbol')"
      :options="
        symbols.map((symbol) => ({ value: symbol.key, label: symbol.key }))
      "
      @update:model-value="setParams({ gol_symbol_key: $event ?? '' })"
    />
    <UiInput
      v-else
      required
      :model-value="selector"
      :label="$t('pipeline.partition.symbol')"
      @update:model-value="setParams({ gol_symbol_key: $event ?? '' })"
    />
    <ul v-if="properties.length" class="break-all text-xs text-muted">
      <li v-for="field in properties" :key="field.key">
        {{ field.name }} · {{ field.typeName }}
      </li>
    </ul>
    <UiInput
      required
      :model-value="String(config.params?.gol_transfer_symbol_key ?? '')"
      :label="$t('pipeline.partition.transfer')"
      @update:model-value="setParams({ gol_transfer_symbol_key: $event ?? '' })"
    />
    <UiInput
      required
      :model-value="features"
      :label="$t('pipeline.partition.features')"
      @update:model-value="chooseFeatures"
    />
    <UiCheckbox
      :label="t('pipeline.discovery.enable')"
      :disabled="incompatible && !plan.discovery"
      :help="incompatible ? t('pipeline.discovery.incompatible') : undefined"
      :model-value="!!plan.discovery"
      @update:model-value="toggleDiscovery"
    />
    <template v-if="plan.discovery">
      <UiCheckbox
        :label="t('pipeline.discovery.schedule')"
        :model-value="config.params?.trigger === 'cron'"
        :help="t('pipeline.discovery.scheduleHelp')"
        @update:model-value="schedule"
      />
      <UiInput
        v-if="config.params?.trigger === 'cron'"
        required
        :label="t('pipeline.review.fields.cron')"
        :help="t('pipeline.fieldHelp.cron')"
        :model-value="String(config.params.cron ?? '')"
        @update:model-value="setParams({ cron: $event ?? '' })"
      />
      <PipelineDiscoverySettings
        :model-value="settings(plan.discovery)"
        @update:model-value="update({ discovery: $event, overrides: {} })"
      />
      <UiCheckbox
        :label="t('pipeline.discovery.investigate')"
        :help="
          t(
            canInvestigate
              ? 'pipeline.discovery.investigateHelp'
              : 'pipeline.discovery.requires',
          )
        "
        :model-value="config.params?.investigate === true"
        :disabled="!canInvestigate && config.params?.investigate !== true"
        @update:model-value="investigate"
      />
    </template>
    <UiCheckbox
      v-if="!plan.discovery"
      :label="t('pipeline.partition.crossed')"
      :disabled="axes.length < 2"
      :model-value="plan.crossed === true"
      @update:model-value="update({ crossed: $event === true, overrides: {} })"
    />
    <UiCheckbox
      v-if="!plan.discovery"
      :label="t('pipeline.partition.predict')"
      :model-value="!!plan.forecast"
      @update:model-value="toggleForecast"
    />
    <template v-if="plan.forecast">
      <UiInput
        required
        :label="t('pipeline.partition.tick')"
        :model-value="String(forecast.tick ?? '')"
        @update:model-value="
          update({ forecast: { ...forecast, tick: $event ?? '' } })
        "
      />
      <UiInput
        v-for="key in ['horizon', 'step']"
        :key="key"
        type="number"
        :min="1"
        :max="key === 'horizon' ? 512 : 2 ** 53"
        required
        :label="t('pipeline.partition.' + key)"
        :model-value="String(forecast[key] ?? '')"
        @update:model-value="
          update({ forecast: { ...forecast, [key]: Number($event) } })
        "
      />
    </template>
    <section
      v-for="(axis, i) in axes"
      :key="i"
      class="grid gap-2 border-t border-layer-border pt-3"
    >
      <UiSelect
        :label="t('pipeline.partition.axis', { n: i + 1 })"
        :model-value="String(axis.kind)"
        :options="
          kinds.map((value) => ({
            value,
            label: t('pipeline.partition.' + value),
          }))
        "
        @update:model-value="
          axisChange(
            i,
            { kind: $event ?? 'category', field: axis.field ?? '' },
            true,
          )
        "
      />
      <UiInput
        required
        :label="t('pipeline.partition.field')"
        :model-value="String(axis.field ?? '')"
        @update:model-value="axisChange(i, { field: $event ?? '' })"
      />
      <UiInput
        v-if="axis.kind === 'h3' || axis.kind === 'grid'"
        required
        :label="t('pipeline.partition.longitude')"
        :model-value="String(axis.longitude ?? '')"
        @update:model-value="axisChange(i, { longitude: $event ?? '' })"
      />
      <UiInput
        v-for="key in axis.kind === 'time'
          ? ['width', 'stride']
          : axis.kind === 'grid'
            ? ['width']
            : axis.kind === 'h3'
              ? ['resolution']
              : []"
        :key="key"
        type="number"
        required
        :min="key === 'resolution' ? 0 : 1"
        :max="key === 'resolution' ? 15 : undefined"
        :label="t('pipeline.partition.' + key)"
        :model-value="
          String(axis[key] ?? (key === 'stride' ? (axis.width ?? '') : ''))
        "
        @update:model-value="axisChange(i, { [key]: Number($event) })"
      />
      <UiButton
        :disabled="axes.length === 1"
        variant="ghost"
        @click="setAxes(axes.filter((_, index) => index !== i))"
        >{{ t("pipeline.partition.remove") }}</UiButton
      >
    </section>
    <UiButton
      variant="secondary"
      :disabled="axes.length >= 12"
      @click="setAxes([...axes, { kind: 'category', field: '' }])"
      >{{ t("pipeline.partition.add") }}</UiButton
    >
    <details>
      <summary class="cursor-pointer">
        {{ t("pipeline.partition.policy") }}
      </summary>
      <p class="my-2 text-sm text-muted">{{ t("pipeline.partition.help") }}</p>
      <UiInput
        v-for="key in plan.discovery
          ? ['min_samples']
          : [
              'min_samples',
              'heterogeneity',
              'uncertainty',
              'loss',
              'interval_width',
            ]"
        :key="key"
        type="number"
        :step="key === 'min_samples' ? 1 : 'any'"
        :min="key === 'min_samples' ? 1 : 0"
        :label="t('pipeline.partition.' + key)"
        :model-value="String(policy[key] ?? '')"
        @update:model-value="numeric(key, $event, true)"
      />
      <UiInput
        v-for="[key, max] in Object.entries({
          workers: 8,
          batch: 64,
          budget: 512,
        })"
        :key="key"
        type="number"
        min="1"
        :max="max"
        :label="t('pipeline.partition.' + key)"
        :model-value="String(plan[key] ?? '')"
        @update:model-value="numeric(key, $event)"
      />
    </details>
    <ScenarioSettings
      v-model="config"
      :feature="features.split(',')[0]?.trim()"
    />
    <PipelinePartitionExplorer
      v-model="plan"
      :pipeline="pipeline"
      :revision="config.params?.trigger === 'cron' ? null : revision"
      :source-id="sourceId"
      :pattern="pattern"
      :group="group"
      :step="step"
      :model="config.model ?? ''"
      :version="String(plan.version ?? '')"
    />
    <UiButton
      v-if="overrides"
      variant="secondary"
      @click="update({ overrides: {} })"
      >{{ t("pipeline.partition.reset", { n: overrides }) }}</UiButton
    >
    <p class="text-sm text-muted">{{ t("pipeline.partition.next") }}</p>
  </div>
</template>

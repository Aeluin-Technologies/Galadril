<script setup lang="ts">
import type { Json } from "~/utils/pipeline";
import {
  parseReport,
  refinePlan,
  type PartitionReport,
} from "~/utils/partition";

const props = defineProps<{
  pipeline: string;
  step: string;
  run?: string;
  model?: string;
  version?: string;
  revision?: string | null;
  group?: string;
  pattern?: string;
  dashboard?: boolean;
}>();
const plan = defineModel<Record<string, Json>>({ default: () => ({}) });
const catalog = usePipelineCatalog();
const reports = shallowRef<PartitionReport[]>([]);
const selected = ref("0");
const report = computed(() => reports.value[Number(selected.value)]);
const status = ref<"idle" | "loading" | "empty" | "failed" | "ready">("idle");
const focus = ref<string | null>(null);
const parent = computed(() =>
  report.value?.nodes.find((node) => node.key === focus.value),
);
const visible = computed(
  () => report.value?.nodes.filter((node) => node.parent === focus.value) ?? [],
);
let epoch = 0;
const clear = () => {
  epoch++;
  catalog.cancel();
  reports.value = [];
  status.value = "idle";
  selected.value = "0";
  focus.value = null;
};
watch(
  [
    () => props.pipeline,
    () => props.step,
    () => props.run,
    () => props.model,
    () => props.version,
    () => props.revision,
    () => plan.value.forecast,
    () => plan.value.crossed,
    () => plan.value.axes,
    () => plan.value.features,
  ],
  clear,
);
watch(selected, () => {
  focus.value = null;
});
onDeactivated(clear);
onMounted(() => window.addEventListener("pengolo-access-invalidated", clear));
onBeforeUnmount(() => {
  clear();
  window.removeEventListener("pengolo-access-invalidated", clear);
});
const load = async () => {
  clear();
  const ticket = epoch;
  status.value = "loading";
  try {
    const rows = await catalog.partitionReports(
      props.pipeline,
      props.step,
      props.run,
    );
    if (ticket !== epoch) return;
    reports.value = rows
      .map((raw) => parseReport(raw, props.pipeline, props.step))
      .filter((r) =>
        props.dashboard
          ? !props.run || r.run === props.run
          : r.model === props.model && r.version === props.version,
      );
    status.value = reports.value.length ? "ready" : "empty";
  } catch {
    if (ticket === epoch) status.value = "failed";
  }
};
onMounted(() => {
  if (props.dashboard) void load();
});
watch([() => props.pipeline, () => props.step, () => props.run], () => {
  if (props.dashboard) void load();
});
const received = (result: PartitionReport) => {
  reports.value = [
    result,
    ...reports.value.filter((r) => r.run !== result.run),
  ].slice(0, 8);
  selected.value = "0";
  focus.value = null;
  status.value = "ready";
};
const refine = (key: string, action: "split" | "merge" | "keep") => {
  if (report.value)
    plan.value = refinePlan(plan.value, report.value, key, action);
};
</script>
<template>
  <div class="grid min-w-0 gap-3">
    <PipelinePartitionRun
      v-if="revision && !dashboard"
      :pipeline="pipeline"
      :step="step"
      :revision="revision"
      :pattern="pattern"
      :group="group"
      :report="report"
      @received="received"
    />
    <UiButton variant="secondary" :action="load">{{
      $t("pipeline.partition.explore")
    }}</UiButton>
    <p v-if="status !== 'idle' && status !== 'ready'" role="status">
      {{ $t("pipeline.partition." + status) }}
    </p>
    <template v-if="report">
      <UiSelect
        v-model="selected"
        :label="$t('pipeline.partition.snapshot')"
        :options="
          reports.map((item, i) => ({
            value: String(i),
            label: [
              item.revision.slice(0, 8),
              item.data.slice(0, 10),
              item.run.slice(0, 10),
            ]
              .filter(Boolean)
              .join(' · '),
          }))
        "
      />
      <p class="break-all text-xs text-muted">
        {{ $t("pipeline.partition.generation") }} {{ report.generation }}
      </p>
      <p class="break-all">{{ report.model }} · {{ report.version }}</p>
      <details>
        <summary>{{ $t("pipeline.partition.methods") }}</summary>
        <p class="break-all">{{ pipeline }} · {{ step }}</p>
        <p class="break-all">{{ report.revision }} · {{ report.data }}</p>
        <p v-if="report.run" class="break-all">{{ report.run }}</p>
        <p v-for="method in report.methods" :key="method.key" class="break-all">
          {{ $t("pipeline.partition." + method.key) }} ·
          {{ method.description }}
        </p>
      </details>
      <PipelineForecast
        v-for="curve in report.forecasts"
        :key="curve.name"
        :series="curve"
        chart
      />
      <p
        v-for="metric in report.aggregate"
        :key="metric.label"
        class="break-all"
      >
        {{ metric.label }} · {{ metric.score }}
      </p>
      <UiButton v-if="parent" variant="ghost" @click="focus = parent.parent"
        >{{ $t("pipeline.partition.up") }} {{ parent.label }}</UiButton
      >
      <section
        v-for="node in visible"
        :key="node.key"
        class="grid gap-2 border-t border-layer-border pt-3"
      >
        <h4 class="break-all">
          <span v-if="node.axis !== null"
            >{{ $t("pipeline.partition.axis", { n: node.axis + 1 }) }} ·
          </span>
          {{ node.label || $t("pipeline.partition.root") }} · {{ node.size }} ·
          {{ $t("pipeline.partition." + node.decision) }}
        </h4>
        <div
          v-for="metric in node.values"
          :key="metric.label"
          class="break-all"
        >
          {{ metric.label }} · {{ metric.score }}
        </div>
        <p
          v-for="signal in node.signals"
          :key="signal.label"
          class="text-xs text-muted"
        >
          {{ $t("pipeline.partition." + signal.label) }} ·
          {{ signal.score.toPrecision(4) }}
        </p>
        <p v-if="node.statistical" class="break-all">
          {{ $t("pipeline.partition.interval", node.statistical) }}
        </p>
        <PipelineForecast
          v-for="curve in node.forecasts"
          :key="curve.name"
          :series="curve"
        />
        <div class="flex flex-wrap gap-1">
          <UiButton
            v-if="node.decision === 'split'"
            variant="secondary"
            @click="focus = node.key"
            >{{ $t("pipeline.partition.children") }}</UiButton
          >
          <UiButton
            v-if="!dashboard && node.decision !== 'leaf'"
            variant="ghost"
            @click="
              refine(node.key, node.decision === 'split' ? 'merge' : 'split')
            "
            >{{
              $t(
                node.decision === "split"
                  ? "pipeline.partition.collapse"
                  : "pipeline.partition.refine",
              )
            }}</UiButton
          >
          <UiButton
            v-if="!dashboard && node.decision !== 'leaf'"
            variant="ghost"
            @click="refine(node.key, 'keep')"
            >{{ $t("pipeline.partition.retain") }}</UiButton
          >
        </div>
      </section>
    </template>
  </div>
</template>

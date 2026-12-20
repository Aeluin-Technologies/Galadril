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
  sourceId?: string;
  pattern?: string;
  dashboard?: boolean;
}>();
const plan = defineModel<Record<string, Json>>({ default: () => ({}) });
const catalog = usePipelineCatalog();
const controls = useTemplateRef<{ prepare: (node: string) => void }>(
  "controls",
);
const reports = shallowRef<PartitionReport[]>([]);
const selected = ref("0");
const report = computed(() => reports.value[Number(selected.value)]);
const status = ref<"idle" | "loading" | "empty" | "failed" | "ready">("idle");
const focus = ref<string | null>(null);
const evidence = ref("");
const findings = computed(() => {
  const discovery = report.value?.discovery;
  if (!discovery) return null;
  const result = new Map<string, typeof discovery.findings>();
  for (const finding of discovery.findings) {
    const list = result.get(finding.node) ?? [];
    list.push(finding);
    result.set(finding.node, list);
  }
  return result;
});
watch(report, () => {
  evidence.value = "";
});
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
    () => plan.value.discovery,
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
const inspect = async (
  result: PartitionReport,
  node: string,
  replay: boolean,
) => {
  clear();
  const ticket = epoch;
  received(result);
  await nextTick();
  if (ticket !== epoch) return;
  focus.value = result.nodes.find((item) => item.key === node)?.parent ?? null;
  if (replay) controls.value?.prepare(node);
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
      ref="controls"
      :pipeline="pipeline"
      :step="step"
      :revision="revision"
      :source-id="sourceId"
      :pattern="pattern"
      :group="group"
      :report="report"
      @received="received"
    />
    <PipelineDiscoveryWorkspace
      v-if="!run"
      :pipeline="pipeline"
      :step="step"
      :revision="revision"
      :dashboard="dashboard"
      :model="model"
      :version="version"
      @inspect="inspect"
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
      <LazyScenarioLab
        v-if="report.scenario"
        :key="report.run"
        :report="report"
        :scenario="report.scenario"
        :pipeline="pipeline"
        :step="step"
        :revision="dashboard ? report.revision : revision"
        :group="group"
        :source-id="sourceId"
        :pattern="pattern"
        @received="received"
        @denied="
          clear();
          status = 'failed';
        "
      />
      <PipelineProcessReport
        v-if="Object.keys(report.tables).length"
        :key="report.run || selected"
        :report="report"
        :reports="reports"
        :pipeline="pipeline"
        :step="step"
        @denied="
          clear();
          status = 'failed';
        "
      />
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
        <template v-if="report.discovery">
          <div
            v-for="finding in findings?.get(node.key) ?? []"
            :key="finding.key"
            class="grid gap-1 break-words"
          >
            <p>
              {{ finding.phenomenon }} ·
              {{ $t("pipeline.discovery." + finding.kind) }} ·
              {{
                $t(
                  finding.active
                    ? "pipeline.discovery.active"
                    : "pipeline.discovery.inactive",
                )
              }}
            </p>
            <p>
              {{ $t("pipeline.discovery.measure") }} {{ finding.value }} ·
              {{ $t("pipeline.discovery.threshold") }} {{ finding.threshold }}
            </p>
            <p v-if="finding.adjusted !== null">
              {{ $t("pipeline.discovery.adjusted") }} {{ finding.adjusted }}
            </p>
            <p v-if="finding.probability !== null">
              {{ $t("pipeline.discovery.probability") }}
              {{ finding.probability }}
            </p>
            <UiButton
              variant="ghost"
              :aria-expanded="evidence === finding.key"
              @click="evidence = evidence === finding.key ? '' : finding.key"
              >{{
                $t(
                  evidence === finding.key
                    ? "pipeline.discovery.hideEvidence"
                    : "pipeline.discovery.viewEvidence",
                )
              }}</UiButton
            >
            <PipelineDiscoveryEvidence
              v-if="evidence === finding.key"
              :discovery="report.discovery"
              :finding="finding"
            />
          </div>
        </template>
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

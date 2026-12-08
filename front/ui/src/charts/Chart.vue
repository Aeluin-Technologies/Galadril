<script setup lang="ts">
import type { Chart, DOMUtils } from "@carbon/charts";
import {
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
} from "vue";
import type { CarbonChartHandle, CarbonChartSpec } from "./types";

const props = defineProps<{ spec: CarbonChartSpec; label: string }>();
const emit = defineEmits<{
  ready: [ready: boolean];
  renderError: [error: unknown];
}>();
const host = ref<HTMLDivElement | null>(null);
let chart: Chart | undefined;
let exporter: DOMUtils | undefined;
let active = false;
let generation = 0;

const stop = () => {
  active = false;
  generation++;
  chart?.destroy();
  chart = undefined;
  exporter = undefined;
  host.value?.replaceChildren();
  emit("ready", false);
};

const start = async () => {
  if (active) return;
  active = true;
  const request = ++generation;
  try {
    const { LineChart, GroupedBarChart, PieChart, DonutChart, DOMUtils } =
      await import("@carbon/charts");
    const element = host.value;
    if (request !== generation || !element?.isConnected) return;

    const { kind, points, options } = props.spec;
    const Renderer = {
      line: LineChart,
      bar: GroupedBarChart,
      pie: PieChart,
      donut: DonutChart,
    }[kind];
    chart = new Renderer(element, {
      data: points.map((point) => ({ ...point })),
      options: { ...options, animations: false },
    });
    const services: unknown = chart.services;
    if (
      services &&
      typeof services === "object" &&
      "domUtils" in services &&
      services.domUtils instanceof DOMUtils
    ) {
      exporter = services.domUtils;
    }
    emit("ready", exporter !== undefined);
  } catch (error: unknown) {
    if (request !== generation) return;
    stop();
    emit("renderError", error);
  }
};

const downloadPng = () => {
  if (!exporter) return false;
  exporter.exportToPNG();
  return true;
};

defineExpose<CarbonChartHandle>({ downloadPng });
onMounted(start);
onActivated(start);
onDeactivated(stop);
onBeforeUnmount(stop);

watch(
  () => props.spec,
  (spec, previous) => {
    if (!chart) return;
    if (spec.kind !== previous.kind) {
      stop();
      void start();
      return;
    }
    if (spec.points !== previous.points) {
      chart.model.setData(spec.points.map((point) => ({ ...point })));
    }
    if (spec.options !== previous.options) {
      chart.model.setOptions({ ...spec.options, animations: false });
    }
  },
);
</script>

<template>
  <div ref="host" role="group" :aria-label="label" />
</template>

<style src="@carbon/charts/styles.css"></style>

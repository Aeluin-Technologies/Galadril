<script setup lang="ts">
import type { Chart, DOMUtils, Events } from "@carbon/charts";
import { Events as ChartEvents } from "@carbon/charts/interfaces";
import {
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  ref,
  watch,
} from "vue";
import type { CarbonChartHandle, CarbonChartSpec } from "./types";

const props = defineProps<{
  spec: CarbonChartSpec;
  label: string;
  selectable?: boolean;
}>();
const emit = defineEmits<{
  ready: [ready: boolean];
  renderError: [error: unknown];
  selectCategory: [category: string];
}>();
const host = ref<HTMLDivElement | null>(null);
let chart: Chart | undefined;
let exporter: DOMUtils | undefined;
let events: Events | undefined;
let active = false;
let generation = 0;

const selectBar = (event: Event) => {
  if (!props.selectable || !(event instanceof CustomEvent)) return;
  const detail: unknown = event.detail;
  if (!detail || typeof detail !== "object" || !("datum" in detail)) return;
  const { datum } = detail;
  if (
    datum &&
    typeof datum === "object" &&
    "category" in datum &&
    typeof datum.category === "string"
  ) {
    emit("selectCategory", datum.category);
  }
};

const stop = () => {
  active = false;
  generation++;
  events?.removeEventListener(ChartEvents.Bar.BAR_CLICK, selectBar);
  events = undefined;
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
    const {
      LineChart,
      GroupedBarChart,
      ComboChart,
      PieChart,
      DonutChart,
      DOMUtils,
      Events: EventService,
    } = await import("@carbon/charts");
    const element = host.value;
    if (request !== generation || !element?.isConnected) return;

    const spec = props.spec;
    const data = spec.points.map((point) => ({ ...point }));
    const Renderer = {
      line: LineChart,
      bar: GroupedBarChart,
      pie: PieChart,
      donut: DonutChart,
    };
    chart =
      spec.kind === "combo"
        ? new ComboChart(element, {
            data,
            options: { ...spec.options, animations: false },
          })
        : new Renderer[spec.kind](element, {
            data,
            options: { ...spec.options, animations: false },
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
    if (
      spec.kind === "bar" &&
      services &&
      typeof services === "object" &&
      "events" in services &&
      services.events instanceof EventService
    ) {
      events = services.events;
      events.addEventListener(ChartEvents.Bar.BAR_CLICK, selectBar);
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
  <div
    ref="host"
    role="group"
    :aria-label="label"
    :class="{ 'carbon-chart--selectable': selectable && spec.kind === 'bar' }"
  />
</template>

<style src="@carbon/charts/styles.css"></style>
<style scoped>
.carbon-chart--selectable :deep([aria-roledescription="bar"]) {
  cursor: pointer;
}
</style>

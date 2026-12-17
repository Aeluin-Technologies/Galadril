<script setup lang="ts">
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { LineChart, ScatterChart } from "echarts/charts";
import { GridComponent } from "echarts/components";
import VChart from "vue-echarts";
import { plottedMember, type plotData } from "~/utils/analyticsVisual.ts";
import type { useCanvasTheme } from "~/composables/useCanvasTheme";

use([CanvasRenderer, LineChart, ScatterChart, GridComponent]);
const props = defineProps<{
  title: string;
  unit: string;
  labels: readonly string[];
  names: readonly string[];
  theme: NonNullable<ReturnType<typeof useCanvasTheme>["value"]>;
  plot: ReturnType<typeof plotData>;
}>();
const emit = defineEmits<{ select: [index: number] }>();
const { t } = useI18n();
const scene = computed(() => {
  const { theme, plot } = props;
  const registry = new Map<string, number>();
  const series = [];
  const legend = [];
  const mark = (value: number | undefined, index: number) => {
    if (value === undefined) return "-";
    const id = String(registry.size);
    registry.set(id, index);
    return { id, value, symbolSize: plot.highlights.has(index) ? 14 : 7 };
  };
  for (const [index, line] of plot.lines.entries()) {
    const color = theme.categories[index % theme.categories.length];
    const name = props.names[index];
    const role = line.measure.role;
    const marker = role === "causal" || role === "discovery";
    if (line.bounds.some(Boolean)) {
      const band = t("analytics.visual.band") + " · " + name;
      legend.push({ name: band, color, symbol: "▬" });
      // The lower edge can be negative. Stack across signs without filling gaps.
      const layer = {
        type: "line",
        stack: String(index),
        stackStrategy: "all",
        symbol: "none",
        lineStyle: { width: 1, color },
        itemStyle: { color },
        silent: true,
        connectNulls: false,
        z: 1,
      };
      series.push({
        ...layer,
        data: line.bounds.map((bounds) => bounds?.lower ?? "-"),
      });
      series.push({
        ...layer,
        name: band,
        areaStyle: { color, opacity: 0.18 },
        data: line.bounds.map((bounds) =>
          bounds ? bounds.upper - bounds.lower : "-",
        ),
      });
    }
    legend.push({
      name,
      color,
      symbol:
        role === "causal"
          ? "◆"
          : role === "discovery"
            ? "▲"
            : role === "forecast"
              ? "■"
              : "●",
    });
    series.push({
      name,
      type: marker ? "scatter" : "line",
      symbol:
        role === "causal"
          ? "diamond"
          : role === "discovery"
            ? "triangle"
            : role === "forecast"
              ? "rect"
              : "circle",
      lineStyle: { color, type: role === "forecast" ? "dashed" : "solid" },
      itemStyle: { color },
      data: line.values.map(mark),
      z: marker ? 4 : 3,
    });
    if (line.baseline.some((value) => value !== undefined)) {
      const baseline = t("analytics.visual.baseline") + " · " + name;
      legend.push({ name: baseline, color, symbol: "○" });
      series.push({
        name: baseline,
        type: marker ? "scatter" : "line",
        symbol: "emptyCircle",
        itemStyle: { color },
        lineStyle: { color, type: "dotted" },
        data: line.baseline.map(mark),
      });
    }
  }
  const axis = {
    axisLabel: { color: theme.mutedText, hideOverlap: true },
    axisLine: { lineStyle: { color: theme.strongBorder } },
  };
  return {
    registry,
    legend,
    option: {
      animation: false,
      textStyle: { fontFamily: theme.font, color: theme.text },
      grid: {
        top: props.unit ? 38 : 16,
        left: 16,
        right: 16,
        bottom: 12,
        containLabel: true,
      },
      xAxis: {
        ...axis,
        type: "category",
        data: props.labels.map((_, i) => String(i)),
        axisLabel: {
          ...axis.axisLabel,
          formatter: (key: string) => {
            const text = props.labels[Number(key)] ?? "";
            return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(text)
              ? text.replace("T", "\n")
              : text;
          },
          width: 128,
          lineHeight: 16,
          overflow: "truncate",
        },
      },
      yAxis: {
        ...axis,
        type: "value",
        name: props.unit,
        nameTextStyle: { color: theme.text },
        splitLine: { lineStyle: { color: theme.border } },
      },
      series,
    },
  };
});
const select = (event: unknown) => {
  const index = plottedMember(event, scene.value.registry);
  if (index !== undefined) emit("select", index);
};
</script>

<template>
  <ul class="flex flex-wrap gap-x-4 gap-y-1 text-ui-meta">
    <li
      v-for="({ name, color, symbol }, index) in scene.legend"
      :key="index"
      class="flex min-w-0 items-center gap-1"
    >
      <span aria-hidden="true" class="text-ui-body" :style="{ color }">{{
        symbol
      }}</span>
      <span class="break-words">{{ name }}</span>
    </li>
  </ul>
  <div role="img" :aria-label="title" class="h-72">
    <VChart
      :option="scene.option"
      :update-options="{ notMerge: true }"
      autoresize
      @click="select"
    />
  </div>
</template>

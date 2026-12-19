<script setup lang="ts">
import { use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { GraphChart, ScatterChart } from "echarts/charts";
import { GeoComponent } from "echarts/components";
import VChart from "vue-echarts";
import { useMapStore } from "~/stores/useMapStore";
import {
  coordinates,
  plottedMember,
  type cellIndex,
} from "~/utils/analyticsVisual.ts";
import type {
  AnalyticsFilter,
  PivotAxis,
  PivotLevel,
  PivotResult,
  Widget,
} from "~/utils/analytics/index.ts";

use([CanvasRenderer, GraphChart, ScatterChart, GeoComponent]);
const props = defineProps<{
  widget: Widget;
  rows: readonly PivotAxis[];
  result: PivotResult;
  lookup: ReturnType<typeof cellIndex>;
  caption: (part: PivotLevel) => string;
}>();
const emit = defineEmits<{
  select: [filters: AnalyticsFilter[]];
  failed: [];
}>();
const { t } = useI18n();
const surface = ref<HTMLElement | null>(null);
const theme = useCanvasTheme(surface);
const mapStore = useMapStore();
const geographic = computed(() => props.widget.kind === "map");
const loaded = ref(false);
let active = true;
onBeforeUnmount(() => {
  active = false;
});
onMounted(async () => {
  if (!geographic.value) return;
  const success = await mapStore.loadMapData("World", "/geo/world.json");
  if (!active) return;
  if (success) loaded.value = true;
  else emit("failed");
});
const selected = computed(
  () =>
    new Set(
      props.result.cells
        .filter((cell) => cell.highlight > 0)
        .map((cell) => cell.row),
    ),
);

const hovered = ref<string>();
const scene = computed(() => {
  const palette = theme.value;
  if (!palette || (geographic.value && !loaded.value)) return;
  const registry = new Map<string, AnalyticsFilter[]>();
  const labels = new Map<string, string>();
  const points = [];
  const nodes = new Map<
    string,
    { id: string; name: string; itemStyle: { color: string | undefined } }
  >();
  const links = [];
  const bind = (members: readonly PivotLevel[], row?: string) => {
    const id = String(registry.size);
    const labelsForMark = members.map(props.caption);
    if (row)
      for (const measure of props.result.measures) {
        const metric = props.lookup(row, "[]", measure.id);
        if (metric?.value != null)
          labelsForMark.push(
            [measure.label, metric.value, measure.unit]
              .filter(Boolean)
              .join(" "),
          );
      }
    labels.set(id, labelsForMark.join(" · "));
    registry.set(
      id,
      members.map((part) => ({ field: part.field, values: [part.value] })),
    );
    return id;
  };
  const node = (part: PivotLevel, side: number) => {
    const key = JSON.stringify([part.field, part.value]);
    const previous = nodes.get(key);
    if (previous) return previous.id;
    const id = bind([part]);
    nodes.set(key, {
      id,
      name: props.caption(part),
      itemStyle: { color: palette.categories[side] },
    });
    return id;
  };
  for (const row of props.rows) {
    const [first, second] = row.path;
    if (!first || !second || first.value === null || second.value === null)
      continue;
    const highlight = selected.value.has(row.key);
    if (geographic.value) {
      const value = coordinates(first.value, second.value);
      if (value)
        points.push({
          id: bind(row.path, row.key),
          name: row.path.slice(2).map(props.caption).join(" · "),
          value,
          symbolSize: highlight ? 16 : 10,
          itemStyle: {
            color: highlight ? palette.categories[1] : palette.categories[0],
            borderColor: palette.surface,
            borderWidth: 1,
          },
        });
    } else {
      links.push({
        id: bind(row.path, row.key),
        source: node(first, 0),
        target: node(second, 1),
        lineStyle: {
          color: highlight ? palette.categories[1] : palette.strongBorder,
          width: highlight ? 4 : 2,
          opacity: 1,
          curveness: 0.12,
        },
      });
    }
  }
  const base = {
    animation: false,
    textStyle: { fontFamily: palette.font, color: palette.text },
    tooltip: { show: false },
  };
  const option = geographic.value
    ? {
        ...base,
        geo: {
          map: "World",
          roam: true,
          itemStyle: {
            areaColor: palette.mutedSurface,
            borderColor: palette.strongBorder,
          },
          emphasis: { disabled: true },
        },
        series: [
          {
            type: "scatter",
            coordinateSystem: "geo",
            data: points,
            label: {
              show: points.length <= 24,
              formatter: "{b}",
              color: palette.text,
              position: "top",
              width: 96,
              overflow: "truncate",
            },
            labelLayout: { hideOverlap: true },
          },
        ],
      }
    : {
        ...base,
        series: [
          {
            type: "graph",
            layout: "circular",
            roam: true,
            symbolSize: 16,
            edgeSymbol: ["none", "arrow"],
            edgeSymbolSize: 8,
            data: Array.from(nodes.values()),
            links,
            emphasis: { focus: "adjacency" },
            label: {
              show: nodes.size <= 32,
              position: "bottom",
              color: palette.text,
              overflow: "truncate",
              width: 92,
            },
            labelLayout: { hideOverlap: true },
          },
        ],
      };
  return { registry, option, labels, count: points.length + links.length };
});
watch(
  () => props.rows,
  () => {
    hovered.value = undefined;
  },
);
const describe = (event: unknown) => {
  if (scene.value) hovered.value = plottedMember(event, scene.value.labels);
};
const select = (event: unknown) => {
  if (!scene.value) return;
  const filters = plottedMember(event, scene.value.registry);
  if (filters) emit("select", filters);
};
</script>

<template>
  <div ref="surface" class="space-y-2">
    <p v-if="!scene" role="status" class="text-ui text-muted">
      {{ t("analytics.visual.loading") }}
    </p>
    <p v-else-if="!scene.count" role="status" class="text-ui text-muted">
      {{ t("analytics.visual.noPlot") }}
    </p>
    <template v-else>
      <div role="img" :aria-label="widget.title" class="h-72">
        <VChart
          :option="scene.option"
          :update-options="{ notMerge: true }"
          autoresize
          @mouseover="describe"
          @globalout="hovered = undefined"
          @click="select"
        />
      </div>
      <p v-if="hovered" class="break-words text-ui-meta">{{ hovered }}</p>
      <p class="text-ui-meta text-muted">
        {{ t(geographic ? "analytics.visual.geo" : "analytics.visual.links") }}
      </p>
      <p v-if="scene.count < rows.length" class="text-ui-meta text-muted">
        {{ t("analytics.visual.omitted") }}
      </p>
    </template>
  </div>
</template>

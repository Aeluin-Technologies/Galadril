<script setup lang="ts">
import { useMapStore } from "@/stores/useMapStore";
import { use, format } from "echarts/core";
import { record } from "../../../shared/records.ts";
import { CanvasRenderer } from "echarts/renderers";
import { ScatterChart, LinesChart } from "echarts/charts";
import {
  GeoComponent,
  TooltipComponent,
  TitleComponent,
} from "echarts/components";
import VChart from "vue-echarts";

const { t } = useI18n();

use([
  CanvasRenderer,
  ScatterChart,
  LinesChart,
  GeoComponent,
  TooltipComponent,
  TitleComponent,
]);

interface PointMeta {
  id: string | number;
  status: string;
  severity: "critical" | "warning" | "normal";
  country: string;
  issue?: string;
  target?: string;
}

interface MapPoint {
  name: string;
  value: [number, number];
  meta: PointMeta;
  targetCoords?: [number, number];
}

function pointMeta(value: unknown): PointMeta | undefined {
  const { id, status, severity, country, issue, target } = record(value);
  if (
    (typeof id !== "string" && typeof id !== "number") ||
    typeof status !== "string" ||
    typeof country !== "string" ||
    (severity !== "critical" && severity !== "warning" && severity !== "normal")
  )
    return;

  return {
    id,
    status,
    severity,
    country,
    ...(typeof issue === "string" ? { issue } : {}),
    ...(typeof target === "string" ? { target } : {}),
  };
}

const props = defineProps<{ points: MapPoint[]; preview?: boolean }>();
const emit = defineEmits<{ (e: "select-node", meta: PointMeta): void }>();

const mapStore = useMapStore();
const currentMap = ref("World");
const mapSurface = ref<HTMLElement | null>(null);
const appearance = useCanvasTheme(mapSurface);
const headingId = useId();

const filteredPoints = computed(() => {
  const activeMap = currentMap.value.trim().toLowerCase();
  if (activeMap === "world") return props.points || [];
  return (props.points || []).filter(
    (p) => p.meta?.country?.trim().toLowerCase() === activeMap,
  );
});

const chartOptions = computed(() => {
  const theme = appearance.value;
  if (!theme || !mapStore.isRegistered(currentMap.value)) return;

  const severityColors: Record<PointMeta["severity"], string> = {
    critical: theme.danger,
    warning: theme.warning,
    normal: theme.success,
  };

  const points = filteredPoints.value;
  const linesData = points
    .filter((p) => p.value && p.targetCoords)
    .map((p) => ({
      coords: [p.value, p.targetCoords],
      lineStyle: {
        color: severityColors[p.meta.severity],
        width: p.meta.severity === "critical" ? 2.5 : 1.5,
        curveness: 0.3,
        opacity: 0.7,
      },
    }));

  return {
    animation: false,
    textStyle: { fontFamily: theme.font, color: theme.text },
    geo: {
      map: currentMap.value,
      roam: !props.preview,
      silent: props.preview ?? false,
      zoom: 1.1,
      label: {
        show: currentMap.value !== "World",
        fontSize: 12,
        color: theme.mutedText,
      },
      itemStyle: {
        areaColor: theme.mutedSurface,
        borderColor: theme.strongBorder,
        borderWidth: 1,
      },
      emphasis: {
        itemStyle: { areaColor: theme.selected, borderColor: theme.accent },
        label: { show: true, color: theme.text },
      },
    },
    tooltip: {
      trigger: "item",
      backgroundColor: theme.surface,
      borderColor: theme.border,
      borderWidth: 1,
      shadowBlur: 0,
      textStyle: { color: theme.text },
      formatter: (params: unknown) => {
        const point = record(params);
        const data = record(point.data);
        const meta = pointMeta(data.meta);
        if (!meta || point.seriesType === "lines") return "";
        const color = severityColors[meta.severity];
        return `
          <div>
            <div style="font-weight: 600; margin-bottom: 4px;">${format.encodeHTML(String(data.name ?? ""))}</div>
            <div style="font-size: 12px; color: ${theme.mutedText};">
              ${t("map_component.status.tooltip_status")} : 
              <span style="color: ${color}; font-weight: 700;">${format.encodeHTML(meta.status)}</span>
            </div>
          </div>
        `;
      },
    },
    series: [
      {
        type: "lines",
        coordinateSystem: "geo",
        zlevel: 1,
        symbol: ["none", "arrow"],
        symbolSize: 6,
        data: linesData,
      },
      {
        type: "scatter",
        coordinateSystem: "geo",
        zlevel: 2,
        data: points,
        symbolSize: 14,
        itemStyle: {
          color: (params: unknown) => {
            const meta = pointMeta(record(record(params).data).meta);
            return meta ? severityColors[meta.severity] : theme.mutedText;
          },
          borderColor: theme.surface,
          borderWidth: 2,
        },
        emphasis: {
          scale: true,
          itemStyle: { borderColor: theme.accent },
        },
      },
    ],
  };
});

const onChartClick = async (params: unknown) => {
  const point = record(params);
  const meta = pointMeta(record(point.data).meta);
  if (point.componentType === "series" && meta) {
    emit("select-node", meta);
    return;
  }
  if (
    point.componentType === "geo" &&
    currentMap.value === "World" &&
    typeof point.name === "string"
  ) {
    const countryName = point.name;
    const success = await mapStore.loadMapData(
      countryName,
      `/geo/${countryName.toLowerCase()}.json`,
    );
    if (success) currentMap.value = countryName;
  }
};

const resetMap = () => (currentMap.value = "World");

onMounted(async () => {
  await mapStore.loadMapData("World", "/geo/world.json");
});
</script>

<template>
  <div
    ref="mapSurface"
    class="cds--layer-one flex h-full w-full flex-col overflow-hidden bg-layer font-sans"
    role="region"
    :aria-labelledby="headingId"
  >
    <header
      class="flex flex-wrap items-start justify-between gap-2 border-b border-layer-border px-4 py-3"
    >
      <div>
        <h2 :id="headingId" class="ui-heading-section">
          {{
            currentMap === "World"
              ? $t("map_component.titles.global_title")
              : currentMap
          }}
        </h2>
        <p v-if="!preview" class="mt-1 text-ui-meta text-muted">
          {{
            currentMap === "World"
              ? $t("map_component.titles.global_subtitle")
              : $t("map_component.titles.regional_subtitle")
          }}
        </p>
      </div>

      <UiButton v-if="currentMap !== 'World'" variant="ghost" @click="resetMap">
        {{ $t("map_component.controls.back_to_global") }}
      </UiButton>
    </header>

    <div class="relative min-h-0 flex-1">
      <VChart
        v-if="chartOptions"
        :key="currentMap"
        :option="chartOptions"
        autoresize
        class="w-full h-full"
        @click="onChartClick"
      />
      <p
        v-else-if="!mapStore.error"
        class="grid h-full place-items-center text-ui text-muted"
        role="status"
      >
        {{ $t("map_component.status.loading") }}
      </p>
      <UiAlert
        v-if="mapStore.error"
        tone="danger"
        class="absolute inset-x-4 bottom-4"
      >
        {{ $t("map_component.status.error_unavailable") }}
      </UiAlert>
    </div>
  </div>
</template>

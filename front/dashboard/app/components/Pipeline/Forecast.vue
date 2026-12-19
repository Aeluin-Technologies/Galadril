<script setup lang="ts">
import type { PredictionSeries } from "~/utils/partition";

const props = defineProps<{ series: PredictionSeries; chart?: boolean }>();
const offset = ref(0);
const rows = computed(() =>
  props.series.ticks.slice(offset.value, offset.value + 20),
);
watch(
  () => props.series,
  () => (offset.value = 0),
);
</script>
<template>
  <div class="grid min-w-0 gap-2">
    <div v-if="chart" class="h-60">
      <LazyWidgetLineChart
        :data="series.point"
        :categories="series.ticks"
        :title="$t('pipeline.partition.point')"
        preview
      />
    </div>
    <div
      tabindex="0"
      role="region"
      :aria-label="$t('pipeline.partition.point')"
      class="overflow-auto"
    >
      <table class="w-full text-right text-xs tabular-nums">
        <caption>
          {{
            series.name
          }}
          ·
          {{
            $t("pipeline.partition.origin", { tick: series.origin })
          }}
        </caption>
        <thead>
          <tr>
            <th scope="col">{{ $t("pipeline.partition.ticks") }}</th>
            <th scope="col">{{ $t("pipeline.partition.point") }}</th>
            <th
              v-for="q in series.quantiles"
              :key="q.probability"
              scope="col"
              class="px-2"
            >
              Q{{ q.probability }}
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(tick, i) in rows" :key="tick">
            <th scope="row">{{ tick }}</th>
            <td>{{ series.point[offset + i] }}</td>
            <td v-for="q in series.quantiles" :key="q.probability" class="px-2">
              {{ q.values[offset + i] }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div v-if="series.point.length > 20" class="flex flex-wrap gap-2">
      <UiButton
        variant="ghost"
        :disabled="offset === 0"
        @click="offset -= 20"
        >{{ $t("pipeline.partition.previousTicks") }}</UiButton
      >
      <UiButton
        variant="ghost"
        :disabled="offset + 20 >= series.point.length"
        @click="offset += 20"
        >{{ $t("pipeline.partition.nextTicks") }}</UiButton
      >
    </div>
  </div>
</template>

<script setup lang="ts">
import type { Search } from "~/utils/optimization";
const props = defineProps<{ search: Search }>();
const { t, locale } = useI18n();
const objectives = computed(() =>
  props.search.draft.objectives.map((o) => ({
    value: o.name,
    label: o.name + " · " + t("optimization." + o.direction),
  })),
);
const horizontal = ref(objectives.value[0]?.value ?? "");
const vertical = ref(objectives.value[1]?.value ?? "");
const axis = (values: number[]) => {
  const min = Math.min(...values),
    max = Math.max(...values);
  const label = new Intl.NumberFormat(locale.value, {
    maximumSignificantDigits: 4,
  });
  return {
    min: label.format(min),
    max: label.format(max),
    position: (v: number) => (min === max ? 0.5 : (v - min) / (max - min)),
  };
};
const chart = computed(() => {
  const data = props.search.candidates.flatMap((c) => {
    const x = c.objectives[horizontal.value],
      y = vertical.value ? c.objectives[vertical.value] : c.cost;
    if (x === undefined || y === undefined) return [];
    return [
      {
        id: c.id,
        x,
        y,
        feasible: c.feasible,
        front: props.search.frontier.includes(c.id),
      },
    ];
  });
  if (!data.length) return null;
  const x = axis(data.map((p) => p.x)),
    y = axis(data.map((p) => p.y));
  return {
    x,
    y,
    points: data.map((p) => ({
      ...p,
      position:
        "translate(" +
        (100 + x.position(p.x) * 375) +
        " " +
        (188 - y.position(p.y) * 165) +
        ")",
    })),
  };
});
</script>
<template>
  <figure v-if="chart" data-frontier class="grid min-w-0 gap-2">
    <figcaption class="ui-heading-section">
      {{ t("optimization.frontier") }}
    </figcaption>
    <div class="grid gap-2 sm:grid-cols-2">
      <UiSelect
        v-model="horizontal"
        :label="t('optimization.horizontal')"
        :options="objectives"
      />
      <UiSelect
        v-model="vertical"
        :label="t('optimization.vertical')"
        :options="[{ value: '', label: t('optimization.cost') }, ...objectives]"
      />
    </div>
    <svg
      viewBox="0 0 510 228"
      class="w-full max-w-2xl"
      role="img"
      :aria-label="t('optimization.frontier')"
    >
      <path d="M92 16V196H482" stroke="currentColor" fill="none" />
      <g fill="currentColor" class="text-sm tabular-nums">
        <text x="100" y="218">{{ chart.x.min }}</text>
        <text x="475" y="218" text-anchor="end">{{ chart.x.max }}</text>
        <text x="85" y="28" text-anchor="end">{{ chart.y.max }}</text>
        <text x="85" y="192" text-anchor="end">{{ chart.y.min }}</text>
      </g>
      <g v-for="p in chart.points" :key="p.id" :transform="p.position">
        <title>{{ p.id }} · {{ p.x }} · {{ p.y }}</title>
        <path v-if="p.front" d="M0 -7L7 0L0 7L-7 0Z" fill="currentColor" />
        <circle
          v-else-if="p.feasible"
          r="4"
          stroke="currentColor"
          fill="none"
        />
        <path v-else d="M-4 -4L4 4M4 -4L-4 4" stroke="currentColor" />
      </g>
    </svg>
    <p class="text-sm">{{ t("optimization.legend") }}</p>
  </figure>
</template>

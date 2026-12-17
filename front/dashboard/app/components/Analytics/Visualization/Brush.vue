<script setup lang="ts">
import type {
  AnalyticsFilter,
  Field,
  PivotLevel,
} from "~/utils/analytics/index.ts";
import { brushFilter } from "~/utils/analyticsVisual.ts";

const props = defineProps<{
  members: readonly PivotLevel[];
  field: Field;
  caption: (part: PivotLevel) => string;
  highlights: ReadonlySet<string>;
}>();
const emit = defineEmits<{ select: [filters: AnalyticsFilter[]] }>();
const { t } = useI18n();
const start = ref(0);
const end = ref(Math.max(props.members.length - 1, 0));
const options = computed(() =>
  props.members.map((part, index) => ({
    value: index,
    label: props.caption(part),
  })),
);
const apply = () => {
  const filter = brushFilter(
    props.field.id,
    props.members.map((m) => m.value),
    start.value,
    end.value,
    ["decimal", "integer", "timestamp"].includes(props.field.kind),
  );
  if (filter) emit("select", [filter]);
};
const pointer = ref<number>();
const indexAt = (event: PointerEvent) => {
  if (!(event.currentTarget instanceof HTMLElement)) return;
  const box = event.currentTarget.getBoundingClientRect();
  if (!box.width) return;
  const index = Math.floor(
    ((event.clientX - box.left) * props.members.length) / box.width,
  );
  return Math.max(0, Math.min(index, props.members.length - 1));
};
const begin = (event: PointerEvent) => {
  const index = indexAt(event);
  if (
    index === undefined ||
    event.button !== 0 ||
    !(event.currentTarget instanceof HTMLElement)
  )
    return;
  pointer.value = event.pointerId;
  event.currentTarget.setPointerCapture(event.pointerId);
  start.value = end.value = index;
};
const move = (event: PointerEvent) => {
  if (pointer.value === event.pointerId)
    end.value = indexAt(event) ?? end.value;
};
const finish = (event: PointerEvent) => {
  if (pointer.value !== event.pointerId) return;
  move(event);
  pointer.value = undefined;
  apply();
};
</script>
<template>
  <div class="space-y-2">
    <p class="text-ui-meta text-muted">
      {{ field.label }} · {{ t("analytics.visual.brush") }}
    </p>
    <div
      aria-hidden="true"
      class="flex h-7 cursor-crosshair touch-pan-y gap-px"
      @pointerdown="begin"
      @pointermove="move"
      @pointerup="finish"
      @lostpointercapture="pointer = undefined"
    >
      <span
        v-for="(member, index) in members"
        :key="index"
        class="flex-1"
        :title="caption(member)"
        :class="[
          index >= Math.min(start, end) && index <= Math.max(start, end)
            ? 'bg-primary-subtle border-b-2 border-primary-foreground'
            : 'bg-surface-muted',
          {
            'border-t-4 border-foreground': highlights.has(
              JSON.stringify(member.value),
            ),
          },
        ]"
      />
    </div>
    <div class="flex flex-wrap items-end gap-2">
      <div class="min-w-0 flex-1 basis-44">
        <UiSelect
          v-model="start"
          :options="options"
          :label="t('analytics.visual.from')"
        />
      </div>
      <div class="min-w-0 flex-1 basis-44">
        <UiSelect
          v-model="end"
          :options="options"
          :label="t('analytics.visual.to')"
        />
      </div>
      <UiButton variant="secondary" size="sm" @click="apply">{{
        t("analytics.visual.apply")
      }}</UiButton>
    </div>
  </div>
</template>

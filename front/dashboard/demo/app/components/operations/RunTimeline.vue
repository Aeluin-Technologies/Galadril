<script setup lang="ts">
import { elapsedSeconds, signalTone } from "./fixtures";
import type { DemoRun } from "./fixtures";
import OpsTimingBar from "./TimingBar.vue";

const props = defineProps<{ run: DemoRun }>();
const selected = ref<DemoRun["steps"][number]>();
watch(
  () => props.run.id,
  () => {
    selected.value = undefined;
  },
);
const total = computed(() => elapsedSeconds(props.run));
</script>

<template>
  <section class="space-y-5 bg-surface p-4">
    <div>
      <h2 class="ui-heading-section">Execution timeline</h2>
      <p class="mt-1 text-ui text-muted">
        Inspect a step to see its outcome and evidence.
      </p>
    </div>

    <div
      class="flex flex-wrap items-center gap-2 text-ui"
      aria-label="Pipeline topology"
      role="group"
    >
      <template v-for="(step, index) in run.steps" :key="step.name">
        <span v-if="index" aria-hidden="true">→</span>
        <UiBadge :tone="signalTone[step.outcome]"
          >{{ step.name }} · {{ step.outcome }}</UiBadge
        >
      </template>
    </div>

    <div class="grid items-start gap-4 lg:grid-cols-[2fr_1fr]">
      <div
        role="region"
        aria-label="Execution timing rows"
        tabindex="0"
        class="min-w-0 overflow-x-auto"
      >
        <UiTable>
          <caption class="sr-only">
            Execution Gantt chart with elapsed time in seconds
          </caption>
          <thead>
            <tr>
              <th scope="col">Step</th>
              <th scope="col">Timeline (0–{{ total }} s)</th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="step in run.steps" :key="step.name">
              <th scope="row">
                <UiButton
                  size="sm"
                  variant="ghost"
                  align="start"
                  :aria-pressed="selected?.name === step.name"
                  @click="selected = step"
                  >{{ step.name }}</UiButton
                >
              </th>
              <td class="min-w-20">
                <OpsTimingBar
                  :start="step.start"
                  :duration="step.elapsed"
                  :total="total"
                  :tone="signalTone[step.outcome]"
                />
                <span class="font-mono text-ui-meta">{{
                  step.elapsed
                    ? `${step.start} s → ${step.start + step.elapsed} s`
                    : "Not started"
                }}</span>
              </td>
              <td>
                <UiBadge :tone="signalTone[step.outcome]" variant="status">{{
                  step.outcome
                }}</UiBadge>
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>

      <div
        v-if="selected"
        class="border border-layer-border p-4"
        aria-live="polite"
      >
        <h3 class="ui-heading-section">{{ selected.name }}</h3>
        <UiBadge
          class="my-3"
          :tone="signalTone[selected.outcome]"
          variant="status"
          >{{ selected.outcome }}</UiBadge
        >
        <p class="text-ui">{{ selected.detail }}</p>
      </div>
    </div>

    <UiAlert
      title="Bottleneck"
      :tone="run.outcome === 'Failed' ? 'warning' : 'info'"
      >{{ run.bottleneck }}</UiAlert
    >
  </section>
</template>

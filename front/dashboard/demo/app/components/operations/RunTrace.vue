<script setup lang="ts">
import OpsTimingBar from "./TimingBar.vue";
import { elapsedSeconds, signalTone } from "./fixtures";
import type { DemoRun } from "./fixtures";

const props = defineProps<{ run: DemoRun }>();
const expanded = ref(true);
const spanRows = useId();
const total = computed(() => elapsedSeconds(props.run));
const spans = computed(() =>
  props.run.steps.filter(({ outcome }) => outcome !== "Waiting"),
);
</script>

<template>
  <section class="min-w-0 bg-surface">
    <div class="space-y-4 p-4">
      <h2 class="ui-heading-section">Traces</h2>
      <dl class="flex flex-wrap gap-6 text-ui">
        <div>
          <dt class="text-muted">Trace</dt>
          <dd class="font-mono">{{ run.id }}</dd>
        </div>
        <div>
          <dt class="text-muted">Elapsed</dt>
          <dd>{{ total }} s</dd>
        </div>
        <div>
          <dt class="text-muted">Captured spans</dt>
          <dd>{{ spans.length + 1 }}</dd>
        </div>
      </dl>
      <div class="space-y-1">
        <OpsTimingBar
          v-for="span in spans"
          :key="span.name"
          :start="span.start"
          :duration="span.elapsed"
          :total="total"
          :tone="signalTone[span.outcome]"
        />
      </div>
    </div>

    <div class="overflow-x-auto">
      <UiTable>
        <caption class="sr-only">
          Synthetic spans in the sales ingestion trace
        </caption>
        <thead>
          <tr>
            <th scope="col">Span</th>
            <th scope="col">Timing (0–{{ total }} s)</th>
            <th scope="col">Outcome</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">
              <UiButton
                variant="ghost"
                size="sm"
                align="start"
                :aria-expanded="expanded"
                :aria-controls="spanRows"
                @click="expanded = !expanded"
                >{{ expanded ? "−" : "+" }} Sales ingestion</UiButton
              >
            </th>
            <td class="min-w-32">
              <OpsTimingBar
                :start="0"
                :duration="total"
                :total="total"
                :tone="signalTone[run.outcome]"
              />
              <span class="font-mono text-ui-meta">0 s → {{ total }} s</span>
            </td>
            <td>
              <UiBadge variant="status" :tone="signalTone[run.outcome]">{{
                run.outcome
              }}</UiBadge>
            </td>
          </tr>
        </tbody>
        <tbody v-show="expanded" :id="spanRows">
          <tr v-for="span in spans" :key="span.name">
            <th scope="row">
              <span class="ps-4">{{ span.name }}</span>
            </th>
            <td>
              <OpsTimingBar
                :start="span.start"
                :duration="span.elapsed"
                :total="total"
                :tone="signalTone[span.outcome]"
              />
              <span class="font-mono text-ui-meta"
                >{{ span.start }} s → {{ span.start + span.elapsed }} s</span
              >
            </td>
            <td>
              <UiBadge variant="status" :tone="signalTone[span.outcome]">{{
                span.outcome
              }}</UiBadge>
            </td>
          </tr>
        </tbody>
      </UiTable>
    </div>
  </section>
</template>

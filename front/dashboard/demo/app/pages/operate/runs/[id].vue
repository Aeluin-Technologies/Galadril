<script setup lang="ts">
import OpsSectionNav from "~/components/operations/SectionNav.vue";
import OpsRunTimeline from "~/components/operations/RunTimeline.vue";
import OpsRunTrace from "~/components/operations/RunTrace.vue";
import {
  elapsedSeconds,
  runs,
  signalTone,
} from "~/components/operations/fixtures";

const route = useRoute();
const run = computed(() => runs.find(({ id }) => id === route.params.id));
const sections = [
  { id: "timeline", label: "Timeline and topology" },
  { id: "logs", label: "Logs" },
  { id: "metrics", label: "Metrics" },
  { id: "traces", label: "Traces" },
  { id: "results", label: "Results" },
];
const view = computed(
  () => sections.find(({ id }) => route.query.view === id)?.id ?? "timeline",
);
const logLevel = ref("");
const logLevels = [
  { value: "", label: "All levels" },
  { value: "Info", label: "Info" },
  { value: "Warning", label: "Warning" },
  { value: "Error", label: "Error" },
];
const visibleLogs = computed(
  () =>
    run.value?.signals.filter(
      ({ level }) => !logLevel.value || logLevel.value === level,
    ) ?? [],
);
const displayNumber = new Intl.NumberFormat("en");
</script>

<template>
  <div v-if="run" class="space-y-6">
    <UiPageHeader
      eyebrow="Operate / Execution history"
      :title="run.id"
      :description="`Sales ingestion · ${run.revision} · ${run.started}`"
    >
      <template #actions
        ><NuxtLink class="cds--link" to="/operate/runs"
          >All executions</NuxtLink
        ></template
      >
    </UiPageHeader>

    <div class="flex flex-wrap items-center gap-4 text-ui">
      <UiBadge :tone="signalTone[run.outcome]" variant="status">{{
        run.outcome
      }}</UiBadge>
      <UiBadge>Recorded demo signal</UiBadge>
      <NuxtLink class="cds--link" to="/explore/sources/sales-ledger"
        >Sales ledger</NuxtLink
      >
    </div>
    <OpsSectionNav label="Execution views" :active="view" :entries="sections" />

    <OpsRunTimeline v-if="view === 'timeline'" :run="run" />

    <section v-else-if="view === 'logs'" class="bg-surface">
      <div class="flex flex-wrap items-end justify-between gap-4 p-4">
        <h2 class="ui-heading-section">Logs</h2>
        <div class="w-full sm:w-48">
          <UiSelect v-model="logLevel" label="Log level" :options="logLevels" />
        </div>
      </div>
      <div v-if="visibleLogs.length" class="overflow-x-auto">
        <UiTable>
          <caption class="sr-only">
            Synthetic logs
          </caption>
          <thead>
            <tr>
              <th scope="col">Offset</th>
              <th scope="col">Level</th>
              <th scope="col">Step</th>
              <th scope="col">Event</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="event in visibleLogs" :key="event.seconds">
              <td class="font-mono">+{{ event.seconds }} s</td>
              <td>{{ event.level }}</td>
              <td>{{ event.step }}</td>
              <td>{{ event.message }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <UiEmptyState
        v-else
        title="No matching events"
        description="Select another level to review the available log messages."
      />
    </section>

    <section v-else-if="view === 'metrics'" class="space-y-4 bg-surface p-4">
      <h2 class="ui-heading-section">Metrics</h2>
      <dl class="grid gap-5 sm:grid-cols-3">
        <div>
          <dt class="text-ui text-muted">Records acquired</dt>
          <dd class="ui-kpi-value">{{ displayNumber.format(run.records) }}</dd>
        </div>
        <div>
          <dt class="text-ui text-muted">Records published</dt>
          <dd class="ui-kpi-value">{{ displayNumber.format(run.accepted) }}</dd>
        </div>
        <div>
          <dt class="text-ui text-muted">Elapsed at snapshot</dt>
          <dd class="ui-kpi-value">{{ elapsedSeconds(run) }} s</dd>
        </div>
      </dl>
      <UiAlert
        v-if="run.outcome === 'Running'"
        title="Execution still running at capture"
        >Final durations and counts are pending in this snapshot.</UiAlert
      >
    </section>

    <OpsRunTrace v-else-if="view === 'traces'" :run="run" />

    <section v-else class="space-y-4 bg-surface p-4">
      <h2 class="ui-heading-section">Results</h2>
      <div v-if="run.accepted" class="space-y-3 text-ui">
        <p>
          {{ displayNumber.format(run.accepted) }} records published to the
          Sales observations dataset.
        </p>
        <NuxtLink class="cds--link" to="/explore/sources/sales-ledger?view=data"
          >Inspect the sales sample</NuxtLink
        >
      </div>
      <UiEmptyState
        v-else
        title="No published results"
        description="Publication requires successful validation and a completed run."
      />
    </section>
  </div>
  <UiEmptyState
    v-else
    title="Execution unavailable"
    description="This identifier does not exist in the demonstration history."
  >
    <NuxtLink class="cds--link" to="/operate/runs">All executions</NuxtLink>
  </UiEmptyState>
</template>

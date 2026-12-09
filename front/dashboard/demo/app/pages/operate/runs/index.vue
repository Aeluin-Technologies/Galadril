<script setup lang="ts">
import { company } from "~/data/company";
import OpsSectionNav from "~/components/operations/SectionNav.vue";
import {
  elapsedSeconds,
  runs,
  signalTone,
} from "~/components/operations/fixtures";

const sections = [
  { id: "runs", label: "Execution history" },
  { id: "deployments", label: "Deployments" },
  { id: "incidents", label: "Incidents and alerts" },
];
const route = useRoute();
const view = computed(
  () => sections.find(({ id }) => route.query.view === id)?.id ?? "runs",
);
const status = ref("");
const options = [
  { label: "All outcomes", value: "" },
  { label: "Succeeded", value: "Succeeded" },
  { label: "Running", value: "Running" },
  { label: "Failed", value: "Failed" },
  { label: "Interrupted", value: "Interrupted" },
];
const visible = computed(() =>
  runs.filter((run) => !status.value || run.outcome === status.value),
);
</script>

<template>
  <div class="space-y-6">
    <UiPageHeader
      eyebrow="Operate / Pipelines"
      title="Operations"
      description="Inspect the sales ingestion pipeline, its executions and associated deployment activity."
    />
    <OpsSectionNav
      label="Operations views"
      :active="view"
      :entries="sections"
    />
    <UiAlert title="Synthetic telemetry"
      >These signals are fixed snapshots for product review.</UiAlert
    >

    <section v-if="view === 'runs'" class="min-w-0 bg-surface">
      <div class="flex flex-wrap items-end justify-between gap-4 p-4">
        <h2 class="ui-heading-section">Execution history</h2>
        <div class="w-full sm:w-48">
          <UiSelect v-model="status" label="Outcome" :options="options" />
        </div>
      </div>
      <div class="overflow-x-auto">
        <UiTable>
          <caption class="sr-only">
            Fixture execution history
          </caption>
          <thead>
            <tr>
              <th scope="col">Execution</th>
              <th scope="col">Pipeline</th>
              <th scope="col">Started</th>
              <th scope="col">Duration</th>
              <th scope="col">Outcome</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in visible" :key="run.id">
              <th scope="row">
                <NuxtLink
                  :to="`/operate/runs/${run.id}`"
                  class="cds--link font-mono"
                  >{{ run.id }}</NuxtLink
                >
              </th>
              <td>Sales ingestion</td>
              <td>{{ run.started }}</td>
              <td>{{ elapsedSeconds(run) }} s</td>
              <td>
                <UiBadge :tone="signalTone[run.outcome]" variant="status">{{
                  run.outcome
                }}</UiBadge>
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </section>

    <section v-else-if="view === 'deployments'" class="bg-surface">
      <h2 class="ui-heading-section p-4">Deployments</h2>
      <div class="overflow-x-auto">
        <UiTable>
          <caption class="sr-only">
            Sales ingestion deployment revisions
          </caption>
          <thead>
            <tr>
              <th scope="col">Revision</th>
              <th scope="col">Environment</th>
              <th scope="col">Promoted</th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row" class="font-mono">pipe-037</th>
              <td>Demo review</td>
              <td>8 Dec 2026 · 11:30 UTC</td>
              <td><UiBadge tone="success" variant="status">Active</UiBadge></td>
            </tr>
            <tr>
              <th scope="row" class="font-mono">pipe-036</th>
              <td>Demo review</td>
              <td>7 Dec 2026 · 17:20 UTC</td>
              <td><UiBadge variant="status">Superseded</UiBadge></td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <div class="p-4">
        <NuxtLink
          :to="{
            path: '/build/registry',
            query: { resource: company.salesPipelineId },
          }"
          class="cds--link"
          >Review pipeline revisions in Registry</NuxtLink
        >
      </div>
    </section>

    <section v-else class="space-y-4 bg-surface p-4">
      <h2 class="ui-heading-section">Incidents and alerts</h2>
      <UiAlert tone="warning" title="Sales ingestion validation failed"
        >Missing order currency in 14 rows.</UiAlert
      >
      <dl class="grid gap-3 text-ui sm:grid-cols-2">
        <div>
          <dt class="text-muted">Incident</dt>
          <dd class="font-mono">inc-42</dd>
        </div>
        <div>
          <dt class="text-muted">State</dt>
          <dd>Investigating</dd>
        </div>
        <div>
          <dt class="text-muted">First observed</dt>
          <dd>8 Dec 2026 · 12:00 UTC</dd>
        </div>
        <div>
          <dt class="text-muted">Execution</dt>
          <dd>
            <NuxtLink class="cds--link" to="/operate/runs/run-1047"
              >run-1047</NuxtLink
            >
          </dd>
        </div>
      </dl>
    </section>
  </div>
</template>

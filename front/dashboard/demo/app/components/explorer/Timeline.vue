<script setup lang="ts">
import { events } from "./knowledge";
import type { EvidenceKind, KnowledgeObject } from "./knowledge";

const props = defineProps<{ object: KnowledgeObject }>();
const emit = defineEmits<{ evidence: [id: string] }>();
const kinds: readonly EvidenceKind[] = [
  "Observation",
  "Hypothesis",
  "Latent identity",
  "Inference",
  "Decision",
];
const kind = ref("");
const options = [
  { value: "", label: "All states" },
  ...kinds.map((kind) => ({ value: kind, label: kind })),
];
const tones: Record<EvidenceKind, "neutral" | "warning" | "info" | "success"> =
  {
    Observation: "neutral",
    Hypothesis: "warning",
    "Latent identity": "warning",
    Inference: "info",
    Decision: "success",
  };
const visible = computed(() =>
  events.filter(
    (event) =>
      event.objectId === props.object.id &&
      (!kind.value || event.kind === kind.value),
  ),
);
</script>

<template>
  <section class="min-w-0 bg-surface" aria-labelledby="timeline-heading">
    <div
      class="flex flex-wrap items-end justify-between gap-4 border-b border-border p-4"
    >
      <div>
        <h2 id="timeline-heading" class="ui-heading-section">Timeline</h2>
        <p class="mt-1 text-ui text-muted">
          Recorded events and knowledge states for {{ object.name }}.
        </p>
      </div>
      <UiSelect
        v-model="kind"
        label="Knowledge state"
        :options="options"
        class="min-w-44"
      />
    </div>
    <ol v-if="visible.length" class="divide-y divide-border">
      <li
        v-for="event in visible"
        :key="event.date + event.title"
        class="grid gap-3 p-4 sm:grid-cols-[9rem_minmax(0,1fr)]"
      >
        <time :datetime="event.date" class="font-mono text-ui-meta">{{
          event.date
        }}</time>
        <div>
          <UiBadge :tone="tones[event.kind]">{{ event.kind }}</UiBadge>
          <h3 class="mt-2 font-semibold">{{ event.title }}</h3>
          <p class="mt-1 text-ui text-muted">{{ event.detail }}</p>
          <button
            v-if="event.evidenceId"
            type="button"
            class="cds--link mt-2"
            @click="emit('evidence', event.evidenceId)"
          >
            View supporting document
          </button>
        </div>
      </li>
    </ol>
    <UiEmptyState
      v-else
      title="No matching events"
      description="Choose another knowledge state or open a related object."
    />
  </section>
</template>

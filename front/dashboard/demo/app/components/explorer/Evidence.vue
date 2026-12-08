<script setup lang="ts">
import { evidence } from "./knowledge";
import type { KnowledgeObject } from "./knowledge";

const props = defineProps<{ object: KnowledgeObject; documentId: string }>();
const emit = defineEmits<{ select: [id: string] }>();
const items = computed(() =>
  evidence.filter((document) => document.objectIds.includes(props.object.id)),
);
const document = computed(() =>
  items.value.find((item) => item.id === props.documentId),
);
</script>

<template>
  <section class="min-w-0 bg-surface" aria-labelledby="evidence-heading">
    <div class="border-b border-border p-4">
      <h2 id="evidence-heading" class="ui-heading-section">
        Documents and evidence
      </h2>
      <p class="mt-1 text-ui text-muted">
        Local excerpts and access-state examples for {{ object.name }}.
      </p>
    </div>
    <div
      v-if="items.length"
      class="grid md:grid-cols-[minmax(14rem,2fr)_minmax(0,3fr)]"
    >
      <ul class="divide-y divide-border md:border-e md:border-border">
        <li
          v-for="item in items"
          :key="item.id"
          class="space-y-1 px-4 py-3"
          :class="{ 'bg-primary-subtle': document?.id === item.id }"
        >
          <button
            type="button"
            class="cds--link text-start"
            :aria-pressed="document?.id === item.id"
            @click="emit('select', item.id)"
          >
            {{ item.name }}
          </button>
          <p class="text-ui-meta text-muted">{{ item.summary }}</p>
        </li>
      </ul>
      <div class="space-y-3 p-4" aria-live="polite">
        <template v-if="document">
          <h3 class="font-semibold">{{ document.name }}</h3>
          <UiAlert
            v-if="document.availability === 'restricted'"
            tone="warning"
            title="Restricted evidence"
          >
            This demo role can see the document record. The contents require
            procurement access.
          </UiAlert>
          <UiAlert
            v-else-if="document.availability === 'unavailable'"
            tone="danger"
            title="Preview unavailable"
          >
            The simulated carrier source returned an error. You can still
            inspect the object and its relationships.
          </UiAlert>
          <blockquote
            v-else
            class="border-s-2 border-border-control ps-3 text-ui"
          >
            {{ document.excerpt }}
          </blockquote>
          <NuxtLink
            class="cds--link"
            :to="{
              path: `/explore/sources/${document.sourceId}`,
              query: { view: 'data', document: document.id },
            }"
          >
            Inspect source
          </NuxtLink>
        </template>
        <p v-else class="text-ui text-muted">
          Select a document to inspect its evidence.
        </p>
      </div>
    </div>
    <UiEmptyState
      v-else
      title="No documents"
      :description="`No evidence documents are attached to ${object.name}.`"
    />
  </section>
</template>

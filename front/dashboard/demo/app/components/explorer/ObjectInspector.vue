<script setup lang="ts">
import { adjacent, objectLabels } from "./knowledge";
import type { KnowledgeObject } from "./knowledge";

const props = defineProps<{ object: KnowledgeObject }>();
const emit = defineEmits<{ select: [id: string] }>();
const open = defineModel<boolean>("open");
const links = computed(() => adjacent(props.object.id));
</script>

<template>
  <UiInspector
    v-model:open="open"
    :title="object.name"
    close-label="Close object inspector"
  >
    <div class="space-y-5 p-4">
      <div>
        <UiBadge>{{ objectLabels[object.type] }}</UiBadge>
        <p class="mt-2 text-ui text-muted">{{ object.description }}</p>
      </div>
      <dl class="space-y-3 border-y border-border py-3 text-ui">
        <div>
          <dt class="text-muted">Object identifier</dt>
          <dd class="font-mono">{{ object.id }}</dd>
        </div>
        <div>
          <dt class="text-muted">Classification</dt>
          <dd>{{ object.detail }}</dd>
        </div>
      </dl>
      <div>
        <h3 class="font-semibold">Relations</h3>
        <ul v-if="links.length" class="mt-2 divide-y divide-border">
          <li
            v-for="{ edge, object: related, direction } in links"
            :key="`${edge.from}-${edge.to}`"
            class="flex flex-wrap items-baseline justify-between gap-2 py-2"
          >
            <span class="text-ui-meta text-muted"
              >{{ direction === "in" ? "Incoming" : "Outgoing" }} ·
              {{ edge.label }}</span
            >
            <UiButton
              size="sm"
              variant="ghost"
              @click="emit('select', related.id)"
            >
              {{ related.name }}
            </UiButton>
          </li>
        </ul>
        <p v-else class="mt-2 text-ui text-muted">No linked objects.</p>
      </div>
      <div v-if="object.type === 'site'" class="border-t border-border pt-3">
        <NuxtLink
          class="cds--link"
          :to="{
            path: '/analyze/dashboards/sales-overview',
            query: { site: object.id },
          }"
        >
          View site sales dashboard
        </NuxtLink>
      </div>
    </div>
  </UiInspector>
</template>

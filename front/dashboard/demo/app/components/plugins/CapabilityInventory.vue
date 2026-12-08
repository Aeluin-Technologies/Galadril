<script setup lang="ts">
import { capabilityKinds, type PluginCapability } from "./catalog";

defineProps<{ capabilities: readonly PluginCapability[] }>();

const inspected = ref<PluginCapability>();
const inspectorOpen = ref(false);

const inspect = (capability: PluginCapability) => {
  inspected.value = capability;
  inspectorOpen.value = true;
};
</script>

<template>
  <section class="min-w-0 bg-surface" aria-labelledby="capabilities-heading">
    <header class="border-b border-border p-4">
      <h2 id="capabilities-heading" class="ui-heading-section">Capabilities</h2>
      <p class="mt-1 text-ui text-muted">
        Inspect a contribution to see its purpose and available workspace links.
      </p>
    </header>
    <div
      class="min-w-0 overflow-x-auto"
      tabindex="0"
      role="region"
      aria-label="Capabilities table"
    >
      <UiTable>
        <caption class="sr-only">
          Plugin capabilities and contribution identifiers
        </caption>
        <thead>
          <tr>
            <th scope="col">Contribution</th>
            <th scope="col">Type</th>
            <th scope="col">Identifier</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="capability in capabilities" :key="capability.id">
            <th scope="row">
              <UiButton
                variant="ghost"
                align="start"
                size="sm"
                @click="inspect(capability)"
              >
                {{ capability.name }}
              </UiButton>
            </th>
            <td>{{ capabilityKinds[capability.kind] }}</td>
            <td class="font-mono text-ui-meta">{{ capability.id }}</td>
          </tr>
        </tbody>
      </UiTable>
    </div>

    <UiInspector
      v-model:open="inspectorOpen"
      :title="inspected?.name ?? 'Contribution'"
    >
      <div v-if="inspected" class="grid gap-4 p-4">
        <span>{{ capabilityKinds[inspected.kind] }}</span>
        <p>{{ inspected.description }}</p>
        <dl>
          <dt class="text-ui-meta text-muted">Identifier</dt>
          <dd class="break-words font-mono text-ui-meta">{{ inspected.id }}</dd>
        </dl>
        <NuxtLink
          v-if="inspected.target"
          :to="inspected.target"
          class="cds--link"
        >
          Open in Studio
        </NuxtLink>
      </div>
    </UiInspector>
  </section>
</template>

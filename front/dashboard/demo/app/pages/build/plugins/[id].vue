<script setup lang="ts">
import {
  pluginCatalog,
  pluginStatusLabels,
} from "~/components/plugins/catalog";

const route = useRoute();
const plugin = computed(() =>
  pluginCatalog.find(({ id }) => id === route.params.id),
);
const dependencies = computed(() =>
  pluginCatalog.filter(({ id }) => plugin.value?.dependencies.includes(id)),
);
</script>

<template>
  <div class="grid gap-6">
    <NuxtLink to="/build/plugins" class="cds--link justify-self-start">
      All plugins
    </NuxtLink>
    <template v-if="plugin">
      <UiPageHeader
        eyebrow="Plugin catalog"
        :title="plugin.name"
        :description="plugin.description"
      >
        <template #actions>
          <UiBadge
            :tone="plugin.status === 'deployed' ? 'success' : 'neutral'"
            variant="status"
          >
            {{ pluginStatusLabels[plugin.status] }}
          </UiBadge>
        </template>
      </UiPageHeader>

      <div
        :key="plugin.id"
        class="grid items-start gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]"
      >
        <div class="grid min-w-0 gap-4">
          <UiCard title="Package details">
            <dl class="grid grid-cols-2 gap-4 md:grid-cols-4">
              <div>
                <dt class="text-ui-meta text-muted">Publisher</dt>
                <dd>{{ plugin.publisher }}</dd>
              </div>
              <div>
                <dt class="text-ui-meta text-muted">Version</dt>
                <dd class="font-mono">{{ plugin.version }}</dd>
              </div>
              <div>
                <dt class="text-ui-meta text-muted">Compatibility</dt>
                <dd>{{ plugin.compatibility }}</dd>
              </div>
              <div>
                <dt class="text-ui-meta text-muted">Dependencies</dt>
                <dd v-if="!dependencies.length">None</dd>
                <dd v-for="dependency in dependencies" :key="dependency.id">
                  <NuxtLink
                    :to="`/build/plugins/${dependency.id}`"
                    class="cds--link"
                  >
                    {{ dependency.name }}
                  </NuxtLink>
                </dd>
              </div>
            </dl>
          </UiCard>
          <PluginsCapabilityInventory :capabilities="plugin.capabilities" />
        </div>
        <PluginsPluginConfiguration
          :plugin-id="plugin.id"
          :plugin-name="plugin.name"
        />
      </div>
    </template>
    <template v-else>
      <UiPageHeader title="Plugin not found" />
      <UiEmptyState
        title="This plugin is unavailable"
        description="Return to the catalog to review the available fixture plugins."
      />
    </template>
  </div>
</template>

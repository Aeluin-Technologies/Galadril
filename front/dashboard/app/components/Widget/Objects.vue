<script setup lang="ts">
import type { WidgetObject } from "~/types/widget-layout";

withDefaults(
  defineProps<{ title?: string; items?: readonly WidgetObject[] }>(),
  {
    title: undefined,
    items: () => [],
  },
);
</script>

<template>
  <UiCard
    :title="title || $t('builder.widgets.objects')"
    class="h-full border-0"
  >
    <p v-if="!items.length" class="text-ui text-muted" role="status">
      {{ $t("builder.objects_empty") }}
    </p>
    <UiTable v-else class="[overflow-wrap:anywhere]">
      <thead>
        <tr>
          <th scope="col">{{ $t("builder.object_name") }}</th>
          <th scope="col">{{ $t("builder.object_id") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in items" :key="item.id">
          <th scope="row">
            <span class="flex items-start gap-2">
              <component
                :is="item.icon"
                v-if="item.icon"
                class="size-4 shrink-0 text-primary-foreground"
                aria-hidden="true"
              />
              {{ item.name }}
            </span>
          </th>
          <td class="font-mono text-ui-meta">{{ item.id }}</td>
        </tr>
      </tbody>
    </UiTable>
  </UiCard>
</template>

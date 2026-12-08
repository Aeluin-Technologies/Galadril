<script setup lang="ts">
import type { WidgetAlert } from "~/types/widget-layout";

withDefaults(
  defineProps<{ title?: string; alerts?: readonly WidgetAlert[] }>(),
  {
    title: undefined,
    alerts: () => [],
  },
);
</script>

<template>
  <UiCard
    :title="title || $t('builder.widgets.alerts')"
    class="h-full border-0"
  >
    <p v-if="!alerts.length" class="text-ui text-muted" role="status">
      {{ $t("builder.alerts_empty") }}
    </p>
    <UiTable v-else class="[overflow-wrap:anywhere]">
      <thead>
        <tr>
          <th scope="col">{{ $t("builder.alert_title") }}</th>
          <th scope="col">{{ $t("builder.alert_time") }}</th>
          <th scope="col">{{ $t("builder.alert_status") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="alert in alerts" :key="alert.id">
          <th scope="row">
            {{ alert.title }}
            <p v-if="alert.meta" class="text-ui-meta text-muted">
              {{ alert.meta }}
            </p>
          </th>
          <td class="font-mono text-ui-meta">{{ alert.time }}</td>
          <td>
            <UiBadge v-if="alert.status" variant="status">{{
              alert.status
            }}</UiBadge>
          </td>
        </tr>
      </tbody>
    </UiTable>
  </UiCard>
</template>

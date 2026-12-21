<script setup lang="ts">
import { transitions, type Source, type Transition } from "~/utils/acquisition";
const props = defineProps<{ source: Source; busy: boolean }>();
defineEmits<{ edit: []; transition: [action: Transition] }>();
const { t } = useI18n();
const spec = computed(() => props.source.spec);
const problem = computed(() =>
  ["error", "unavailable"].includes(props.source.status),
);
</script>
<template>
  <UiCard
    as="article"
    :title="source.id"
    :description="
      spec
        ? t('sources.identity', {
            version: source.version,
            connector: spec.connector,
            connection: spec.connection,
            selection: spec.selection,
          })
        : t('sources.redacted')
    "
  >
    <template #actions>
      <div class="flex flex-wrap gap-3">
        <UiBadge>{{ t(`sources.states.${source.state}`) }}</UiBadge>
        <UiBadge variant="status" :tone="problem ? 'danger' : 'info'">{{
          t(`sources.status.${source.status}`)
        }}</UiBadge>
      </div>
    </template>
    <div v-if="spec" class="space-y-2 text-ui [overflow-wrap:anywhere]">
      <p>
        {{ t("sources.destination") }} · {{ spec.pipelineId }} ·
        {{ spec.ontologyId }}
      </p>
      <p class="font-mono text-muted">{{ t("sources.pin", spec) }}</p>
      <p>
        {{
          t("sources.scope", {
            group: spec.group,
            classification: t(`sources.classes.${spec.classification}`),
          })
        }}
      </p>
      <p>{{ t("sources.schedule", spec) }}</p>
      <UiAlert v-if="problem" tone="warning">{{
        t("sources.recover")
      }}</UiAlert>
    </div>
    <template #footer>
      <div class="flex flex-wrap gap-2">
        <UiButton
          v-if="
            spec &&
            ['draft', 'validated', 'suspended'].includes(source.state) &&
            source.status !== 'testing'
          "
          variant="secondary"
          :disabled="busy"
          @click="$emit('edit')"
          >{{ t("sources.edit") }}</UiButton
        >
        <UiButton
          v-for="action in transitions(source)"
          :key="action"
          :variant="
            action === 'delete' || action === 'revoke' ? 'danger' : 'secondary'
          "
          :disabled="busy"
          @click="$emit('transition', action)"
          >{{ t(`sources.action.${action}`) }}</UiButton
        >
      </div>
    </template>
  </UiCard>
</template>

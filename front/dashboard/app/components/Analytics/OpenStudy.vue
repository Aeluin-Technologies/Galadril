<script setup lang="ts">
import { studyBoard } from "~/utils/boards/study";
import type { Definition } from "~/utils/analytics/index";
defineEmits<{ open: [view: Definition] }>();
const { t } = useI18n();
const entity = ref(""),
  run = ref("");
const view = computed(() => {
  try {
    return studyBoard(entity.value.trim(), run.value.trim(), (key) =>
      t("study." + key),
    );
  } catch {
    return undefined;
  }
});
</script>
<template>
  <details class="bg-layer p-4">
    <summary class="cursor-pointer ui-heading-section">
      {{ t("study.open") }}
    </summary>
    <div class="mt-4 grid items-start gap-3 md:grid-cols-3">
      <UiInput v-model="entity" required :label="t('study.entity')" />
      <UiInput
        v-model="run"
        :label="t('study.pin')"
        :help="t('study.pinHelp')"
      />
      <UiButton :disabled="!view" @click="view && $emit('open', view)">{{
        t("study.load")
      }}</UiButton>
    </div>
  </details>
</template>

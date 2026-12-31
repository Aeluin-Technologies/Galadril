<script setup lang="ts">
import type { Study } from "~/utils/analytics/study";
import StudyComparison from "./StudyComparison.vue";

const props = defineProps<{ studies: Study[] }>();
const { locale } = useI18n();
const language = computed(() => (locale.value.startsWith("fr") ? "fr" : "en"));
const route = useRoute();
const selected = computed({
  get: () =>
    props.studies.find((item) => item.id === route.query.study)?.id ??
    props.studies[0]?.id ??
    "",
  set: (study: string) => {
    if (props.studies.some((item) => item.id === study))
      void navigateTo(
        {
          path: route.path,
          query: { ...route.query, study },
          hash: route.hash,
        },
        { replace: true },
      );
  },
});
const options = computed(() =>
  props.studies.map((study) => ({
    value: study.id,
    label: study.title[language.value],
  })),
);
const active = computed(() =>
  props.studies.find((study) => study.id === selected.value),
);
const expert = ref(false);
</script>
<template>
  <div class="min-w-0 space-y-6">
    <div class="grid items-end gap-4 md:grid-cols-2">
      <UiSelect
        v-model="selected"
        :options="options"
        :label="$t('extensionStudy.topic')"
      />
      <UiCheckbox v-model="expert" :label="$t('extensionStudy.expert')" />
    </div>
    <StudyComparison
      v-if="active"
      :key="active.id"
      :study="active"
      :language="language"
      :expert="expert"
    />
  </div>
</template>

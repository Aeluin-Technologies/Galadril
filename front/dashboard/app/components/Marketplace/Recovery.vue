<script setup lang="ts">
defineProps<{ pending: boolean }>();
const choice = defineModel<string>({ required: true });
const name = useId();
</script>
<template>
  <fieldset class="cds--fieldset grid gap-2">
    <legend class="cds--label">{{ $t("marketplace.recovery.choice") }}</legend>
    <label class="flex items-center gap-2"
      ><UiRadio
        v-model="choice"
        :name="name"
        value="resume"
        :disabled="pending"
      />{{ $t("marketplace.recovery.resume") }}</label
    >
    <label class="flex items-center gap-2"
      ><UiRadio
        v-model="choice"
        :name="name"
        value="fresh"
        :disabled="pending"
      />{{ $t("marketplace.recovery.fresh") }}</label
    >
    <p class="marketplace-secondary">
      {{ $t("marketplace.recovery.warning") }}
    </p>
  </fieldset>
</template>

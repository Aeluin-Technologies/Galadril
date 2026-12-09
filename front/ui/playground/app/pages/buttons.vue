<script setup lang="ts">
import { PencilSquareIcon } from "@heroicons/vue/20/solid";

const variants = ["primary", "secondary", "ghost", "danger"] as const;
const sizes = ["sm", "md", "lg"] as const;
</script>
<template>
  <main class="p-6">
    <h1>Button state contracts</h1>
    <div class="my-4 flex flex-wrap gap-3">
      <UiButton v-for="variant in variants" :key="variant" :variant="variant">
        {{ variant }} action
      </UiButton>
      <UiIconButton
        v-for="size in sizes"
        :key="size"
        :label="`Edit (${size})`"
        :icon="PencilSquareIcon"
        :size="size"
      />
      <UiButton variant="ghost" aria-pressed="true" align="start">
        Selected action
      </UiButton>
    </div>
    <div class="flex flex-wrap gap-3">
      <UiButton
        v-for="variant in variants"
        :key="variant"
        :variant="variant"
        disabled
        >{{ variant }} disabled</UiButton
      >
      <fieldset disabled><UiButton>Inherited disabled</UiButton></fieldset>
      <UiButton loading>Pending action</UiButton>
    </div>
  </main>
</template>

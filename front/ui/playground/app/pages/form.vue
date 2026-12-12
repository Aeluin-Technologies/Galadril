<script setup lang="ts">
const quantity = ref(2);
const shared = ref(false);
const notes = ref("");
const approved = ref<string[]>([]);
const route = useRoute();
const preview = ref(false);
</script>

<template>
  <main
    class="space-y-4 bg-canvas p-6 text-foreground"
    :class="{ 'studio-extension-surface': route.query.surface === 'extension' }"
  >
    <h1>Dashboard form contracts</h1>
    <form>
      <label for="quantity">Quantity</label>
      <UiInput
        id="quantity"
        v-model.number="quantity"
        type="number"
        min="0"
        name="quantity"
      />
      <UiSelect
        v-model="shared"
        label="Access"
        name="access"
        :options="[
          { value: false, label: 'Personal' },
          { value: true, label: 'Shared' },
        ]"
      />
      <UiTextarea v-model="notes" label="Instructions" name="notes" />
      <UiTextarea label="Message" variant="composer" />
      <UiCheckbox v-model="approved" value="analyst" label="Analyst" />
      <UiCheckbox v-model="approved" value="operator" label="Operator" />
      <output aria-label="Quantity value">{{ quantity + 1 }}</output>
      <output aria-label="Access value">{{
        shared ? "shared" : "personal"
      }}</output>
      <output aria-label="Selected roles">{{ approved.join(",") }}</output>
    </form>
    <template v-if="route.query.surface === 'extension'">
      <UiButton @click="preview = true">Preview settings</UiButton>
      <UiDialog
        v-model:open="preview"
        class="studio-extension-surface"
        title="Settings preview"
      >
        <p>Review the proposed configuration.</p>
      </UiDialog>
    </template>
  </main>
</template>

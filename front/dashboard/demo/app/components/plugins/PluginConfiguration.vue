<script setup lang="ts">
import { getFixtureAccess, type FixtureRole, type PluginId } from "./catalog";
import { usePluginSuggestions } from "./suggestions";

const props = defineProps<{ pluginId: PluginId; pluginName: string }>();
const role = ref<FixtureRole>("reviewer");
const roles = [
  { value: "reviewer", label: "Catalog reviewer" },
  { value: "maintainer", label: "Workspace maintainer" },
] as const;
const suggestions = usePluginSuggestions();
const configured = computed(() => suggestions.value[props.pluginId] === true);
const draft = ref(configured.value);
const feedback = ref("");

const canConfigure = computed(() => getFixtureAccess(role.value, "configure"));

watch(role, () => {
  draft.value = configured.value;
  feedback.value = "";
});

const save = () => {
  if (!canConfigure.value) return;

  suggestions.value[props.pluginId] = draft.value;
  feedback.value = "Configuration saved for this demo session.";
};
</script>

<template>
  <UiCard title="Permissions and configuration">
    <div class="grid gap-5">
      <UiSelect v-model="role" label="Demo review profile" :options="roles" />
      <dl class="grid gap-3">
        <div class="flex flex-wrap justify-between gap-2">
          <dt>Discover catalog metadata</dt>
          <dd><UiBadge tone="success" variant="status">Allowed</UiBadge></dd>
        </div>
        <div class="flex flex-wrap justify-between gap-2">
          <dt>Edit local configuration</dt>
          <dd>
            <UiBadge v-if="canConfigure" tone="success" variant="status"
              >Allowed</UiBadge
            >
            <UiBadge v-else tone="warning" variant="status">Restricted</UiBadge>
          </dd>
        </div>
      </dl>
      <p class="text-ui text-muted">
        Capability execution and approval are outside this demo. Configuration
        applies to the current session.
      </p>
      <form class="grid justify-items-start gap-4" @submit.prevent="save">
        <UiCheckbox
          v-model="draft"
          :disabled="!canConfigure"
          :label="`Include ${props.pluginName} in this session’s suggested contributions`"
        />
        <UiButton
          type="submit"
          :disabled="!canConfigure || draft === configured"
        >
          Save local configuration
        </UiButton>
        <p v-if="feedback" role="status" class="text-ui">{{ feedback }}</p>
      </form>
    </div>
  </UiCard>
</template>

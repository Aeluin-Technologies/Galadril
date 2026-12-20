<script setup lang="ts">
import { parseObject } from "#shared/records.ts";
import {
  bindModel,
  capabilities,
  type ModelProfile,
  type Binding,
} from "~/utils/model-profile";

const props = defineProps<{
  platform: boolean;
  profile: ModelProfile;
  busy: boolean;
}>();
const emit = defineEmits<{ save: [profile: ModelProfile] }>();
const { t } = useI18n();
const capability = ref("generation");
const deployment = ref("");
const slot = ref("");
const query = ref("");
const pair = ref("");
const invalid = ref(false);
const eligible = computed(() =>
  props.profile.deployments
    .filter((d) =>
      props.profile.definitions.some(
        (m) =>
          m.id === d.definition && m.capabilities.includes(capability.value),
      ),
    )
    .map((d) => ({ label: d.id, value: d.id })),
);
watch(capability, () => {
  deployment.value = "";
  query.value = "";
  pair.value = "";
  invalid.value = false;
});
const remove = (item: Binding) =>
  emit("save", {
    ...props.profile,
    bindings: props.profile.bindings.filter((other) => other !== item),
  });
const isolated = computed(
  () =>
    props.platform &&
    props.profile.deployments.some(
      (d) => d.id === deployment.value && d.target.kind === "private",
    ),
);
const save = () => {
  invalid.value = false;
  try {
    const role =
      capability.value === "embedding"
        ? {
            query_deployment: query.value,
            embedding_profile: parseObject(pair.value),
          }
        : {};
    const selected = bindModel(props.profile, {
      slot: isolated.value
        ? "document.privacy"
        : props.platform
          ? null
          : slot.value.trim() || null,
      capability: capability.value,
      deployment: deployment.value,
      ...role,
    });
    emit("save", selected);
  } catch {
    invalid.value = true;
  }
};
</script>
<template>
  <div class="space-y-5">
    <UiCard
      :title="t('models.bindings')"
      :description="t(platform ? 'models.platformIntro' : 'models.inheritance')"
    >
      <div
        v-for="item in profile.bindings"
        :key="item.capability + ':' + item.slot"
        class="flex flex-wrap items-center gap-3 border-b border-border py-3"
      >
        <div class="min-w-0 flex-1 break-words">
          <strong
            >{{ item.capability }} ·
            {{ item.slot || t("models.default") }}</strong
          >
          <p>
            {{ item.deployment }}
            <span v-if="item.query_deployment">
              / {{ item.query_deployment }}</span
            >
          </p>
          <p v-if="item.embedding_profile" class="break-all font-mono text-xs">
            {{ item.embedding_profile.space_id }}
          </p>
        </div>
        <UiButton variant="ghost" :disabled="busy" @click="remove(item)">{{
          t(platform ? "models.remove" : "models.inherit")
        }}</UiButton>
      </div>
      <p v-if="!profile.bindings.length" class="text-muted">
        {{ t(platform ? "models.noModels" : "models.empty") }}
      </p>
    </UiCard>
    <UiCard as="form" :title="t('models.bind')" @submit.prevent="save">
      <div class="grid gap-4 md:grid-cols-2">
        <UiSelect
          v-model="capability"
          :label="t('models.capability')"
          :options="capabilities.map((value) => ({ value, label: value }))"
        />
        <UiInput
          v-if="!platform"
          v-model="slot"
          :label="t('models.slot')"
          :help="t('models.defaultHelp')"
          maxlength="128"
        />
        <UiSelect
          v-model="deployment"
          :label="t('models.deployment')"
          :options="eligible"
          required
        />
        <p v-if="isolated">document.privacy</p>
        <template v-if="capability === 'embedding'">
          <UiSelect
            v-model="query"
            :label="t('models.query')"
            :options="eligible"
            required
          />
          <UiTextarea
            v-model="pair"
            class="md:col-span-2"
            :label="t('models.pair')"
            :help="t('models.pairHelp')"
            rows="6"
            required
          />
        </template>
      </div>
      <UiAlert v-if="invalid" tone="danger">{{ t("models.invalid") }}</UiAlert>
      <UiButton
        class="mt-4"
        type="submit"
        :loading="busy"
        :disabled="!deployment || (capability === 'embedding' && !query)"
        >{{ t("models.apply") }}</UiButton
      >
    </UiCard>
  </div>
</template>

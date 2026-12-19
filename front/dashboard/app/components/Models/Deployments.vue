<script setup lang="ts">
import type {
  ModelProfile,
  Target,
  ModelArtifact,
} from "~/utils/model-profile";
import { capabilities } from "~/utils/model-profile";
const props = defineProps<{
  profile: ModelProfile;
  busy: boolean;
  platform: boolean;
}>();
const emit = defineEmits<{ save: [profile: ModelProfile] }>();
const { t } = useI18n();
const options = (values: string[]) =>
  values.map((value) => ({ label: value, value }));
const local = ref(false);
const draft = reactive({
  id: "",
  model: "",
  revision: "",
  capability: "generation",
  connection: "",
  runtime: "llama-gguf",
  maxBatch: 1,
  context: 8192,
  cpus: 1,
  gpus: 0,
  modalities: "text",
  input: "",
  output: "",
  streaming: false,
});
const artifact = reactive<ModelArtifact>({
  version: "",
  license: "",
  weights: "",
  tokenizer: "",
  preprocessing: "",
});
const runtimes = computed(() => {
  switch (draft.capability) {
    case "scientific":
      return props.platform ? ["gliner"] : [];
    case "generation":
      return ["llama-gguf"];
    case "embedding":
      return props.platform ? ["qwen3", "qwen3-vl"] : ["qwen3"];
    case "reranking":
      return ["bge", "qwen-reranker"];
    default:
      return [];
  }
});
const isolated = computed(() => local.value && draft.runtime === "gliner");
watch(isolated, (active) => {
  draft.input = active ? "private-sources" : "";
  draft.output = active ? "pseudonymized-text" : "";
  if (active) {
    draft.streaming = false;
    draft.maxBatch = 1;
    draft.modalities = "text";
    draft.context = 65536;
  }
});
const localChat = computed(
  () => local.value && draft.capability === "generation",
);
watch(runtimes, (values) => {
  draft.runtime = values[0] ?? "";
  if (!draft.runtime) local.value = false;
});
watch(localChat, (active) => {
  if (active) {
    draft.gpus = 0;
    draft.streaming = false;
    draft.maxBatch = 1;
    draft.modalities = "text";
  }
});
const duplicate = computed(
  () =>
    props.profile.definitions.some((d) => d.id === draft.id) ||
    props.profile.deployments.some((d) => d.id === draft.id),
);
const submit = () => {
  if (
    duplicate.value ||
    (local.value ? !runtimes.value.includes(draft.runtime) : !draft.connection)
  )
    return;
  const target: Target = isolated.value
    ? { kind: "private", runtime: "gliner", artifact: { ...artifact } }
    : local.value
      ? {
          kind: "ray",
          runtime: draft.runtime,
          artifact: { ...artifact },
          cpus: Number(draft.cpus),
          gpus: Number(draft.gpus),
        }
      : { kind: "remote", connection: draft.connection };
  emit("save", {
    ...props.profile,
    definitions: [
      ...props.profile.definitions,
      {
        id: draft.id,
        model: draft.model,
        capabilities: [draft.capability],
        modalities: draft.modalities
          .split(",")
          .map((s) => s.trim())
          .sort(),
        input_schema: draft.input || draft.capability + ".input.v1",
        output_schema: draft.output || draft.capability + ".output.v1",
        context: Number(draft.context),
        max_batch: Number(draft.maxBatch),
        streaming: draft.streaming,
        partition: "none",
        composition: "single",
      },
    ],
    deployments: [
      ...props.profile.deployments,
      {
        id: draft.id,
        definition: draft.id,
        revision: draft.revision,
        available: true,
        target,
      },
    ],
  });
};
const toggle = (id: string) =>
  emit("save", {
    ...props.profile,
    deployments: props.profile.deployments.map((d) =>
      d.id === id ? { ...d, available: !d.available } : d,
    ),
  });
</script>
<template>
  <div class="space-y-5">
    <UiCard :title="t('models.deployments')">
      <div
        v-for="d in profile.deployments"
        :key="d.id"
        class="flex flex-wrap items-center gap-4 border-b border-border py-3"
      >
        <div class="min-w-0 flex-1 break-words">
          <strong>{{ d.id }} · {{ d.revision }}</strong>
          <p>
            {{
              d.target.kind === "ray"
                ? "Ray · " + d.target.runtime
                : d.target.kind === "private"
                  ? "Scribe · " + d.target.runtime
                  : d.target.connection
            }}
          </p>
          <p v-if="d.target.kind === 'ray'" class="text-sm text-muted">
            {{ d.target.cpus }} CPU · {{ d.target.gpus }} GPU ·
            {{ d.target.artifact.license }} · {{ d.target.artifact.version }}
          </p>
          <p
            v-for="item in profile.definitions.filter(
              (item) => item.id === d.definition,
            )"
            :key="item.id"
            class="text-sm text-muted"
          >
            {{ item.model }} · {{ item.capabilities.join(", ") }} ·
            {{ item.modalities.join(", ") }} ·
            {{
              t("models.constraints", {
                batch: item.max_batch,
                context: item.context,
              })
            }}
            <br />
            {{ item.input_schema }} → {{ item.output_schema }} ·
            {{ item.partition }} · {{ item.composition }}
            <span v-if="item.streaming"> · {{ t("models.streaming") }}</span>
          </p>
        </div>
        <UiButton variant="secondary" :disabled="busy" @click="toggle(d.id)">{{
          t(d.available ? "models.disable" : "models.enable")
        }}</UiButton>
      </div>
      <p v-if="!profile.deployments.length">{{ t("models.noModels") }}</p>
    </UiCard>
    <UiCard as="form" :title="t('models.createModel')" @submit.prevent="submit">
      <div class="grid gap-4 md:grid-cols-2">
        <UiInput
          v-model="draft.id"
          :label="t('models.id')"
          :error="duplicate ? t('models.duplicate') : undefined"
          required
        />
        <UiInput v-model="draft.model" :label="t('models.model')" required />
        <UiInput
          v-model="draft.revision"
          :label="t('models.modelRevision')"
          required
        />
        <UiSelect
          v-model="draft.capability"
          :label="t('models.capability')"
          :options="options(capabilities)"
        />
        <UiInput
          v-model="draft.modalities"
          :disabled="localChat || isolated"
          :label="t('models.modalities')"
          required
        />
        <UiInput
          v-model="draft.context"
          :label="t('models.context')"
          type="number"
          :min="localChat ? 512 : 1"
          :max="localChat ? 8192 : undefined"
          required
        />
        <UiInput
          v-model="draft.maxBatch"
          :disabled="localChat || isolated"
          :label="t('models.batch')"
          type="number"
          min="1"
          max="4096"
          required
        />
        <UiCheckbox
          v-model="draft.streaming"
          :disabled="localChat || isolated"
          :label="t('models.streaming')"
        />
        <UiInput
          v-model="draft.input"
          :disabled="isolated"
          :label="t('models.input')"
          :placeholder="draft.capability + '.input.v1'"
        />
        <UiInput
          v-model="draft.output"
          :disabled="isolated"
          :label="t('models.output')"
          :placeholder="draft.capability + '.output.v1'"
        />
        <UiCheckbox
          v-model="local"
          :disabled="!runtimes.length"
          :label="
            t(
              draft.capability === 'scientific'
                ? 'models.private'
                : 'models.ray',
            )
          "
        />
        <UiSelect
          v-if="!local"
          v-model="draft.connection"
          :label="t('models.connection')"
          :options="options(profile.connections.map((c) => c.id))"
          required
        />
        <template v-else>
          <p class="md:col-span-2">{{ t("models.importHelp") }}</p>
          <UiSelect
            v-model="draft.runtime"
            :options="options(runtimes)"
            :label="t('models.runtime')"
            required
          />
          <UiInput
            v-model="artifact.version"
            :label="t('models.artifactVersion')"
            required
          />
          <UiInput
            v-model="artifact.license"
            :label="t('models.license')"
            required
          />
          <UiInput
            v-if="!isolated"
            v-model="draft.cpus"
            label="CPU"
            type="number"
            min="1"
            max="256"
            required
          />
          <UiInput
            v-if="!isolated"
            v-model="draft.gpus"
            :disabled="localChat || isolated"
            label="GPU"
            type="number"
            min="0"
            max="64"
            required
          />
          <UiInput
            v-model="artifact.weights"
            :label="t('models.weights')"
            pattern="[a-f0-9]{64}"
            required
          />
          <UiInput
            v-model="artifact.tokenizer"
            :label="t('models.tokenizer')"
            pattern="[a-f0-9]{64}"
            required
          />
          <UiInput
            v-model="artifact.preprocessing"
            :label="t('models.preprocessing')"
            pattern="[a-f0-9]{64}"
            required
          />
        </template>
      </div>
      <UiButton
        class="mt-4"
        type="submit"
        :loading="busy"
        :disabled="duplicate || (!local && !draft.connection)"
        >{{ t(local ? "models.import" : "models.createModel") }}</UiButton
      >
    </UiCard>
  </div>
</template>

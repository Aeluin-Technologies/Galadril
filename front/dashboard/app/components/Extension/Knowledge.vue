<script setup lang="ts">
import type { ExtensionRelease } from "~/utils/extension-ui";
import type { LinkedRecord } from "~/utils/plugin-instances";
import { exchange } from "~/utils/plugin-api";
import {
  certifiedResult,
  knowledgeSelector,
  previousProof,
  type SavedProof,
} from "~/utils/plugin-knowledge";

const props = defineProps<{
  release: ExtensionRelease;
  workspaceId: string;
  root: LinkedRecord;
}>();
const saved = defineModel<SavedProof | undefined>("saved", { required: true });
const emit = defineEmits<{ denied: [] }>();
const { session } = useAccount();
const { releases } = useNuxtApp().$extensionUi;
const prior = computed(() => previousProof(saved.value, props.root));
const program = ref(prior.value?.selector.program ?? "");
const predicate = ref(prior.value?.selector.predicate ?? "");
const terms = ref(prior.value?.selector.arguments.join(", ") ?? "");
const selector = computed(() =>
  knowledgeSelector(program.value, predicate.value, terms.value),
);
const result = shallowRef<ReturnType<typeof certifiedResult>>();
const replayed = ref(false);
const pending = ref(false);
let request: AbortController | undefined;
const clear = () => {
  request?.abort();
  request = undefined;
  result.value = undefined;
  replayed.value = false;
  pending.value = false;
};
const reset = () => {
  clear();
  program.value = "";
  predicate.value = "";
  terms.value = "";
};
watch(
  [program, predicate, terms],
  () => {
    clear();
    saved.value = undefined;
  },
  { flush: "sync" },
);
watch(
  [
    () => props.root,
    () => props.release,
    () => props.workspaceId,
    () => session.value?.subject,
    () => session.value?.tenant,
    () => releases.value.includes(props.release),
  ],
  () => {
    reset();
    saved.value = undefined;
  },
  { flush: "sync" },
);
onBeforeUnmount(clear);
onDeactivated(reset);

const evaluate = async (mode: "fresh" | "recheck" | "revise") => {
  const selected = selector.value;
  if (!selected || pending.value) return;
  const replay = mode === "recheck" ? result.value : undefined;
  const previous = mode === "revise" ? prior.value : undefined;
  if ((mode === "recheck" && !replay) || (mode === "revise" && !previous))
    return;
  clear();
  if (!session.value || !releases.value.includes(props.release)) {
    emit("denied");
    return;
  }
  const current = new AbortController();
  request = current;
  pending.value = true;
  const root = props.root;
  try {
    const raw = await exchange(props.release, props, current.signal, {
      operation: "knowledge",
      instance_id: root.id,
      expected_revision: String(root.revision),
      ...selected,
      ...(replay ? { proof: replay.proof } : {}),
      ...(previous ? { previous_proof: previous.proof } : {}),
    });
    if (current.signal.aborted) return;
    const verified = certifiedResult(raw, root.revision, replay);
    result.value = verified;
    replayed.value = !!replay;
    saved.value = {
      instance: root.id,
      generation: root.generation,
      sourceRevision: root.sourceRevision,
      digest: root.sha256,
      revision: root.revision,
      selector: selected,
      proof: verified.proof,
    };
  } catch {
    if (!current.signal.aborted) emit("denied");
  } finally {
    if (request === current) {
      request = undefined;
      pending.value = false;
    }
  }
};
</script>
<template>
  <form
    class="studio-extension-stack"
    autocomplete="off"
    @submit.prevent="evaluate('fresh')"
  >
    <p class="studio-extension-description">
      {{ $t("knowledge.help", { revision: root.revision }) }}
    </p>
    <div class="studio-extension-group">
      <UiInput
        v-model="program"
        :label="$t('knowledge.program')"
        required
        maxlength="64"
        :disabled="pending"
      />
      <UiInput
        v-model="predicate"
        :label="$t('knowledge.predicate')"
        required
        maxlength="64"
        :disabled="pending"
      />
      <UiInput
        v-model="terms"
        :label="$t('knowledge.arguments')"
        :help="$t('knowledge.terms')"
        required
        maxlength="1024"
        :disabled="pending"
      />
    </div>
    <div class="studio-extension-actions">
      <UiButton type="submit" :disabled="!selector" :loading="pending">{{
        $t("knowledge.evaluate")
      }}</UiButton>
      <UiButton
        v-if="prior"
        variant="secondary"
        :disabled="pending"
        @click="evaluate('revise')"
        >{{ $t("knowledge.update", { revision: prior.revision }) }}</UiButton
      >
      <UiButton
        v-if="result"
        variant="secondary"
        :disabled="pending"
        @click="evaluate('recheck')"
        >{{ $t("knowledge.recheck") }}</UiButton
      >
    </div>
    <div v-if="result" role="status" class="studio-extension-stack">
      <p>{{ $t("knowledge." + result.status) }}</p>
      <p class="studio-extension-description">
        {{
          $t(replayed ? "knowledge.verified" : "knowledge.saved", {
            revision: result.revision,
          })
        }}
      </p>
    </div>
  </form>
</template>

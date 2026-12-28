<script setup lang="ts">
import type { ExtensionRelease, BusinessContext } from "~/utils/extension-ui";
import {
  pluginQuestion,
  fieldConsent,
  eligibleFields,
  eligibleQuestions,
  type LinkedRecord,
} from "~/utils/plugin-instances";
import {
  pengoloMutation,
  pengoloOperation,
  pengoloRequest,
} from "~/utils/pengolo-api";
import { parseGenerationReplay } from "~/utils/pengolo-replay";
import { isTerminalStatus } from "~/utils/pengolo";
import { usePengoloModels } from "~/stores/usePengoloModels";
import { record, text } from "../../../shared/records.ts";

const props = defineProps<{
  release: ExtensionRelease;
  workspaceId: string;
  root: LinkedRecord;
  context: BusinessContext;
}>();
const emit = defineEmits<{ denied: [] }>();
const models = usePengoloModels();
const { session } = useAccount();
const options = computed(() =>
  models.models.map(({ alias }) => ({ value: alias, label: alias })),
);
const selected = ref("");
const prompt = ref("");
const fields = computed(() => eligibleFields(props.root, props.context));
const questions = computed(() => eligibleQuestions(props.root, props.context));
const shared = ref<string[]>([]);
const deduction = computed(() =>
  questions.value.some(({ name }) => shared.value.includes(name)),
);
const approved = ref(false);
const resetConsent = () => {
  approved.value = false;
};
watch([shared, prompt, selected], resetConsent, { flush: "sync" });
const toggle = (name: string, checked?: boolean) => {
  shared.value = checked
    ? [...shared.value, name]
    : shared.value.filter((field) => field !== name);
};
const pending = ref(false);
const answer = ref("");
const request = new AbortController();
const refresh = async () => {
  await models.refresh(true);
  if (!request.signal.aborted) selected.value = models.selected;
};
onMounted(refresh);
const clear = () => {
  request.abort();
  prompt.value = "";
  shared.value = [];
  answer.value = "";
};
watch(
  () => [
    props.root,
    props.context,
    session.value?.subject,
    session.value?.tenant,
  ],
  () => {
    clear();
    emit("denied");
  },
  { flush: "sync" },
);
onBeforeUnmount(clear);
onDeactivated(clear);

const readId = (raw: unknown) => {
  const id = text(record(raw).id);
  if (!/^[a-f0-9]{32}$/.test(id))
    throw new Error("Invalid temporary reference");
  return id;
};

/** Read only the terminal answer of this generation. Never open it in a stored chat. */
const ask = async () => {
  if (
    pending.value ||
    !prompt.value.trim() ||
    (shared.value.length > 0 && !approved.value) ||
    !options.value.some((entry) => entry.value === selected.value)
  )
    return;
  const owner = session.value;
  if (!owner || request.signal.aborted) return;
  const sameOwner = () =>
    session.value?.subject === owner.subject &&
    session.value.tenant === owner.tenant;
  answer.value = "";
  pending.value = true;
  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(180000)]);
  let chat: string | undefined;
  let generation: string | undefined;
  try {
    const input = pluginQuestion(
      {
        ...props.release,
        workspaceId: props.workspaceId,
        instanceId: props.root.id,
      },
      selected.value,
      prompt.value,
      fieldConsent(props.root, props.context, shared.value, approved.value),
    );
    shared.value = [];
    const result = record(
      await pengoloMutation<unknown>("sendPengolo", input, signal),
    );
    signal.throwIfAborted();
    chat = readId(result.chat);
    generation = readId(result.generation);
    if (record(record(result.generation).data).chatId !== chat)
      throw new Error("Wrong temporary scope");
    let after = 0;
    while (!signal.aborted) {
      const response = await pengoloRequest<unknown>(
        pengoloOperation("Events"),
        { id: generation, temporary: true, after },
        signal,
      );
      signal.throwIfAborted();
      const page = parseGenerationReplay(response);
      if (page.generationId !== generation) throw new Error("Wrong generation");
      if (isTerminalStatus(page.status)) {
        const message = page.message;
        if (
          page.status !== "completed" ||
          message?.role !== "assistant" ||
          message.sourceUnavailable ||
          message.generationId !== generation ||
          !message.text
        )
          throw new Error("Answer unavailable");
        answer.value = message.text;
        generation = undefined;
        return;
      }
      after = page.events.at(-1)?.sequence ?? after;
      await new Promise((resolve) => window.setTimeout(resolve, 1500));
    }
    signal.throwIfAborted();
  } catch {
    if (!request.signal.aborted) emit("denied");
  } finally {
    pending.value = false;
    if (generation && sameOwner())
      await pengoloMutation(
        "cancelPengolo",
        { id: generation, temporary: true },
        AbortSignal.timeout(5000),
      ).catch(() => undefined);
    if (chat && sameOwner())
      await pengoloMutation(
        "closePengoloTemporary",
        { id: chat },
        AbortSignal.timeout(5000),
      ).catch(() => undefined);
  }
};
</script>
<template>
  <form class="studio-extension-stack" autocomplete="off" @submit.prevent="ask">
    <p class="studio-extension-description">{{ $t("instances.isolated") }}</p>
    <p v-if="models.loading" role="status">{{ $t("extensionUi.loading") }}</p>
    <template v-else-if="!options.length">
      <UiAlert tone="warning">{{ $t("extensionUi.noResults") }}</UiAlert>
      <UiButton variant="secondary" :action="refresh">{{
        $t("instances.reload")
      }}</UiButton>
    </template>
    <template v-else>
      <UiSelect
        v-model="selected"
        :options="options"
        :label="$t('instances.model')"
        :disabled="pending"
        required
      />
      <UiInput
        v-model="prompt"
        :label="$t('instances.question')"
        :disabled="pending"
        required
        maxlength="32768"
      />
      <fieldset
        v-if="fields.length || questions.length"
        class="cds--fieldset studio-extension-group"
      >
        <legend class="cds--label">{{ $t("instances.fields") }}</legend>
        <UiCheckbox
          v-for="field in fields"
          :key="field.name"
          :model-value="shared.includes(field.name)"
          :disabled="pending || deduction"
          :label="field.name + ' · ' + field.value"
          class="studio-extension-value whitespace-pre-wrap"
          @update:model-value="toggle(field.name, $event)"
        />
        <UiCheckbox
          v-for="question in questions"
          :key="question.name"
          :model-value="shared.includes(question.name)"
          :disabled="
            pending || (!!shared.length && !shared.includes(question.name))
          "
          :label="
            $t('instances.conclusionChoice', {
              name: question.name,
              program: question.program,
              predicate: question.predicate,
              args: question.arguments.join(', '),
            })
          "
          class="studio-extension-value whitespace-pre-wrap"
          @update:model-value="toggle(question.name, $event)"
        />
        <UiCheckbox
          v-if="shared.length"
          v-model="approved"
          :disabled="pending"
          :label="
            $t(
              deduction ? 'instances.conclusionConsent' : 'instances.consent',
              {
                model: selected,
                revision: root.revision,
              },
            )
          "
        />
      </fieldset>
      <UiButton
        type="submit"
        :loading="pending"
        :disabled="!!shared.length && !approved"
        >{{ $t("instances.send") }}</UiButton
      >
    </template>
    <p
      v-if="answer"
      class="studio-extension-value whitespace-pre-wrap"
      role="status"
    >
      <bdi>{{ answer }}</bdi>
    </p>
  </form>
</template>

<script setup lang="ts">
import {
  PlusIcon,
  ArrowUpIcon,
  StopIcon,
  PaperClipIcon,
  DocumentTextIcon,
  GlobeAltIcon,
  ShareIcon,
  UserGroupIcon,
  XMarkIcon,
  CheckIcon,
} from "@heroicons/vue/24/outline";
import { onClickOutside } from "@vueuse/core";
import { usePengoloUi } from "~/stores/usePengoloUi";
import { usePengoloChats } from "~/stores/usePengoloChats";
import { usePengoloModels } from "~/stores/usePengoloModels";
import { usePengoloProjects } from "~/stores/usePengoloProjects";
import { usePengoloAgents } from "~/stores/usePengoloAgents";
import { usePengoloLibrary } from "~/stores/usePengoloLibrary";
import type { MenuItem } from "@galadril/ui/types";
import type { FileRecord } from "~/utils/pengolo-api";
import { modelDisplayName, sealedSkill } from "~/utils/pengolo";

const { t } = useI18n();
const props = defineProps<{ busy?: boolean }>();
const emit = defineEmits<{
  submit: [shareWithIsolatedReviewers: boolean];
  stop: [];
}>();
const ui = usePengoloUi();
const chats = usePengoloChats();
const identity = useAccount();
const previewFile = shallowRef<{
  id: string;
  name: string;
  mime: string;
  size: number;
} | null>(null);
function previewAttachment(file: FileRecord) {
  previewFile.value = {
    id: file.id,
    name: file.data.name,
    mime: file.data.mime,
    size: file.data.size,
  };
}
watch(
  [() => identity.session.value?.subject, () => identity.session.value?.tenant],
  () => (previewFile.value = null),
);
watch(
  () => ui.files.some((file) => file.id === previewFile.value?.id),
  (present) => {
    if (!present) previewFile.value = null;
  },
);
onDeactivated(() => (previewFile.value = null));
const models = usePengoloModels();
const modelLabel = computed(
  () =>
    modelDisplayName(
      models.models.find((model) => model.alias === models.selected)?.model ||
        models.selected,
    ) ||
    t(
      models.loading
        ? "pengolo.copy.loading_models"
        : "pengolo.copy.no_compatible_models",
    ),
);
const modelItems = computed<MenuItem[]>(() => [
  ...models.models.map((model) => ({
    id: `model:${model.alias}`,
    label: modelDisplayName(model.model || model.alias),
    icon: model.alias === models.selected ? CheckIcon : undefined,
  })),
  {
    id: "thinking-effort",
    label: t("pengolo.modelChoice.effort"),
    description: t("pengolo.modelChoice.fixedEffort"),
    disabled: true,
  },
]);
function chooseModel(id: string) {
  const model = models.models.find((model) => `model:${model.alias}` === id);
  if (model) models.selected = model.alias;
}
const library = usePengoloLibrary();
const uploads = usePengoloFileUpload();
const menu = ref(false);
const menuElement = ref<HTMLElement | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const projects = usePengoloProjects();
const agents = usePengoloAgents();
const teams = useSpecialistTeams();
const shareWithIsolatedReviewers = ref(false);
const canShareWithIsolatedReviewers = computed(
  () =>
    ui.files.length > 0 &&
    agents.items.some(
      (agent) =>
        agent.data.readOnly &&
        agents.selected.includes(agent.id) &&
        agent.data.skillIds.some((id) => sealedSkill(id, agents.catalog)),
    ),
);
watch(
  [
    () => ui.projectId,
    () => ui.files.map((file) => file.id),
    () => agents.selected.slice(),
  ],
  () => {
    shareWithIsolatedReviewers.value = false;
  },
);
function submit() {
  emit(
    "submit",
    canShareWithIsolatedReviewers.value && shareWithIsolatedReviewers.value,
  );
}
const agentPicker = ref(false);
const documentProject = computed(() =>
  ui.temporary ||
  projects.items.find((project) => project.id === ui.projectId)?.data
    .contextMode === "personal"
    ? null
    : ui.projectId,
);
const expanded = computed(
  () =>
    teams.activeTeams.value.length > 0 ||
    ui.files.length > 0 ||
    !!ui.graphContext ||
    library.uploading > 0 ||
    ui.prompt.includes("\n") ||
    ui.prompt.length > 90,
);
const picker = ref(false);
watch(
  () => ui.draftVersion,
  () => {
    menu.value = false;
    picker.value = false;
    agentPicker.value = false;
  },
);
onClickOutside(menuElement, () => {
  menu.value = false;
});
function select(file: FileRecord) {
  if (!ui.files.some((item) => item.id === file.id) && ui.files.length < 8)
    ui.files.push(file);
  picker.value = false;
}
async function upload(event: Event) {
  const input = event.target;
  if (!(input instanceof HTMLInputElement)) return;
  const files = Array.from(input.files ?? []);
  input.value = "";
  menu.value = false;
  await uploads.attach(files);
}

function submitPrompt() {
  if (!props.busy && ui.prompt.trim() && models.selected && !library.uploading)
    submit();
}
</script>

<template>
  <form :class="['p-composer', { expanded }]" @submit.prevent="submitPrompt">
    <UiCheckbox
      v-if="canShareWithIsolatedReviewers"
      v-model="shareWithIsolatedReviewers"
      :label="$t('pengolo.execution.shareAttachments')"
      :disabled="busy"
    />
    <div v-if="ui.graphContext || ui.files.length" class="p-file-chips">
      <span v-if="ui.graphContext" class="p-chip" role="status">
        <ShareIcon aria-hidden="true" />{{ ui.graphContext.kind }} ·
        {{ ui.graphContext.id }}
        <UiIconButton
          :icon="XMarkIcon"
          :label="$t('pengolo.copy.remove_data_context')"
          :disabled="busy"
          @click="ui.graphContext = null"
        />
      </span>
      <div
        v-for="file in ui.files"
        :key="file.id"
        class="inline-flex max-w-full items-center gap-1"
      >
        <UiButton
          variant="secondary"
          size="sm"
          class="min-w-0"
          :aria-label="file.data.name"
          :tooltip="file.data.name"
          @click="previewAttachment(file)"
        >
          <DocumentTextIcon
            class="size-5 shrink-0 text-info"
            aria-hidden="true"
          />
          <span class="max-w-64 truncate">{{ file.data.name }}</span>
        </UiButton>
        <UiIconButton
          :icon="XMarkIcon"
          :label="$t('pengolo.copy.remove_value0', { value0: file.data.name })"
          :disabled="busy"
          @click="ui.files = ui.files.filter((item) => item.id !== file.id)"
        />
      </div>
    </div>
    <div class="p-composer-input">
      <div ref="menuElement" class="p-tools">
        <UiIconButton
          variant="ghost"
          type="button"
          :aria-expanded="menu"
          :icon="PlusIcon"
          :label="$t('pengolo.copy.add_files_and_tools')"
          :loading="busy"
          @click="menu = !menu"
        /><Transition name="p-pop"
          ><div
            v-if="menu"
            class="p-menu"
            role="menu"
            @keydown.esc="menu = false"
          >
            <UiButton
              variant="ghost"
              type="button"
              role="menuitem"
              align="start"
              class="w-full"
              @click="
                agentPicker = true;
                menu = false;
              "
              ><UserGroupIcon aria-hidden="true" />{{
                $t("pengolo.copy.specialist_agents")
              }}<span>{{ agents.selected.length || "" }}</span></UiButton
            >
            <UiButton
              variant="ghost"
              type="button"
              role="menuitem"
              align="start"
              class="w-full"
              @click="fileInput?.click()"
            >
              <PaperClipIcon />{{ $t("pengolo.copy.attach_files") }}</UiButton
            ><UiButton
              variant="ghost"
              type="button"
              role="menuitem"
              align="start"
              class="w-full"
              :disabled="ui.temporary && !ui.withLibrary"
              @click="
                picker = true;
                menu = false;
              "
            >
              <PaperClipIcon />{{
                $t("pengolo.copy.choose_from_library")
              }}</UiButton
            ><UiButton
              variant="ghost"
              type="button"
              role="menuitem"
              align="start"
              class="w-full"
              :disabled="!ui.webAvailable"
              :title="
                ui.webAvailable
                  ? $t(
                      'pengolo.copy.let_pengolo_search_and_read_public_sources',
                    )
                  : $t(
                      'pengolo.copy.web_search_is_not_configured_for_this_workspace',
                    )
              "
              @click="
                ui.webEnabled = !ui.webEnabled;
                menu = false;
              "
            >
              <GlobeAltIcon />{{ $t("pengolo.copy.web_search")
              }}<span>{{
                ui.webEnabled ? $t("pengolo.copy.on") : ""
              }}</span></UiButton
            >
          </div></Transition
        >
      </div>
      <AiPromptEditor
        v-model="ui.prompt"
        :label="$t('pengolo.copy.message_pengolo')"
        :placeholder="$t('pengolo.copy.ask_pengolo')"
        :disabled="busy"
        :has-prefix="ui.webEnabled"
        @remove-prefix="ui.webEnabled = false"
        @submit="submitPrompt"
      >
        <template #prefix>
          <UiButton
            variant="ghost"
            class="p-active-tool"
            :tooltip="false"
            :aria-label="$t('pengolo.copy.disable_web_search')"
            :disabled="busy"
            @click="ui.webEnabled = false"
          >
            <span class="p-tool-label text-info">
              <span class="p-tool-symbol">
                <GlobeAltIcon class="p-tool-globe" aria-hidden="true" />
                <XMarkIcon class="p-tool-remove" aria-hidden="true" />
              </span>
              {{ $t("pengolo.copy.web_search") }}
            </span>
          </UiButton>
        </template>
      </AiPromptEditor>
    </div>
    <div class="p-composer-actions">
      <input
        ref="fileInput"
        class="sr-only"
        type="file"
        :aria-label="$t('pengolo.copy.attach_files')"
        multiple
        accept=".pdf,.txt,.csv,.png,.jpg,.jpeg,.webp"
        @change="upload"
      />
      <span class="p-spacer" />
      <UiButton
        v-for="team in teams.activeTeams.value"
        :key="team.id"
        variant="ghost"
        size="sm"
        @click="agentPicker = true"
        ><UserGroupIcon class="size-4" aria-hidden="true" />{{
          team.name
        }}</UiButton
      >
      <UiMenu
        variant="ghost"
        :label="modelLabel"
        :aria-label="$t('pengolo.copy.model')"
        class="p-model-trigger"
        :disabled="busy || models.loading || !models.models.length"
        :items="modelItems"
        @select="chooseModel"
      />
      <span v-if="library.uploading" class="p-muted" role="status">{{
        $t("pengolo.copy.uploading")
      }}</span>
      <UiIconButton
        v-if="busy"
        variant="primary"
        type="button"
        :icon="StopIcon"
        :label="$t('pengolo.copy.stop_generation')"
        @click="emit('stop')"
      /><UiIconButton
        v-else
        variant="primary"
        type="submit"
        :tooltip="false"
        :disabled="
          !ui.prompt.trim() || !models.selected || library.uploading > 0
        "
        :icon="ArrowUpIcon"
        :label="$t('pengolo.copy.send_message')"
      />
    </div>
    <UiDialog
      :open="picker"
      :title="$t('pengolo.copy.attach_from_library')"
      @close="picker = false"
      ><AiLibrary
        v-if="picker"
        :project-id="documentProject"
        picker
        @select="select"
    /></UiDialog>
    <AiAgentPicker :open="agentPicker" @close="agentPicker = false" />
    <LazyAiDocumentPreview
      v-if="previewFile"
      :file="previewFile"
      :temporary-session="ui.temporary ? chats.active?.id : undefined"
      @close="previewFile = null"
    />
  </form>
</template>

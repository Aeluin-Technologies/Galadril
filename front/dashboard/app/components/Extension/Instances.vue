<script setup lang="ts">
import type { BusinessContext, ExtensionRelease } from "~/utils/extension-ui";
import { referenceSymbol } from "~/utils/plugin-instances";
import { usePluginInstances } from "~/composables/usePluginInstances";

const props = defineProps<{
  release: ExtensionRelease;
  context: BusinessContext;
  entryId: string;
}>();
const { t } = useI18n();
const {
  workspaceId,
  symbol,
  schema,
  rows,
  linked,
  savedProof,
  cursor,
  draft,
  filter,
  value,
  pending,
  status,
  edit,
  denied,
  execute,
} = usePluginInstances(props);
const uploading = ref(false);
watch(draft, () => {
  uploading.value = false;
});
const symbols = computed(() =>
  [...props.context.roots, ...props.context.relations].map((name) => ({
    label: name,
    value: name,
  })),
);
const tool = ref<"vault" | "question" | "search" | "rank" | "knowledge">();
const hasObservations = computed(() =>
  schema.value?.fields.some(
    ({ name, type }) => name === "observations" && type === "String",
  ),
);
watch(
  linked,
  () => {
    tool.value = undefined;
  },
  { flush: "sync" },
);
const fields = computed(() => [
  { label: t("instances.all"), value: "" },
  ...(schema.value?.fields.map(({ name }) => ({ label: name, value: name })) ??
    []),
]);
const booleanOptions = computed(() => [
  { label: t("extensionUi.yes"), value: "true" },
  { label: t("extensionUi.no"), value: "false" },
]);
const enrolling = ref(false);
const vaultPending = ref(false);
watch(
  () => draft.value?.id,
  () => {
    enrolling.value = false;
  },
  { flush: "sync" },
);
const cancel = () => {
  draft.value = undefined;
  status.value = "idle";
};
</script>

<template>
  <UiCard :title="context.ontologyId">
    <div class="studio-extension-stack">
      <form
        class="flex flex-wrap items-end gap-3"
        autocomplete="off"
        @submit.prevent="execute('load')"
      >
        <ExtensionWorkspacePicker
          v-model="workspaceId"
          :disabled="pending || !!draft"
          :personal="release.installationId"
        />
        <UiSelect
          v-model="symbol"
          :label="$t('instances.type')"
          :options="symbols"
          :disabled="pending || !!draft"
        />
        <template v-if="schema?.fields.length">
          <UiSelect
            v-model="filter"
            :options="fields"
            :label="$t('instances.field')"
            :disabled="pending || !!draft"
          />
          <UiInput
            v-if="filter"
            v-model="value"
            :label="$t('instances.exact')"
            :disabled="pending || !!draft"
          />
        </template>
        <UiButton
          type="submit"
          :variant="schema ? 'secondary' : 'primary'"
          :disabled="!!draft"
          :loading="pending && !draft"
          >{{ $t("instances.load") }}</UiButton
        >
      </form>
      <UiAlert
        v-if="status !== 'idle'"
        :tone="status === 'saved' ? 'success' : 'danger'"
        >{{ $t("instances." + status) }}</UiAlert
      >
      <template v-if="schema">
        <ExtensionProceedingLinks
          v-if="
            draft?.revision &&
            symbol === 'Proceeding' &&
            context.ontologyId === 'law.core' &&
            schema.definition.module_version === '0.10.0' &&
            context.roots.includes('ProceedingLink') &&
            context.roots.includes('ExhibitReference')
          "
          :key="draft.id"
          :root="draft.id"
          :revision="draft.revision"
          :workspace-id="workspaceId"
          :release="release"
          :context="context"
        />
        <template
          v-if="
            draft &&
            context.vault.length &&
            !workspaceId.startsWith('project:') &&
            /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(draft.id)
          "
        >
          <UiButton
            variant="secondary"
            :disabled="pending || vaultPending"
            @click="enrolling = !enrolling"
            >{{ $t("instances.vault") }}</UiButton
          >
          <template v-if="enrolling">
            <p class="studio-extension-description">
              {{ $t("instances.beforeSave") }}
            </p>
            <ExtensionVault
              v-model:pending="vaultPending"
              :resource-id="draft.id"
              :workspace-id="workspaceId"
              :release="release"
              :slots="context.vault"
            />
          </template>
        </template>
        <form
          v-if="draft"
          class="studio-extension-stack"
          autocomplete="off"
          @submit.prevent="!uploading && !vaultPending && execute('save')"
        >
          <h3 class="ui-heading-section">
            {{
              draft.revision
                ? $t("instances.revision", { revision: draft.revision })
                : $t("instances.new")
            }}
          </h3>
          <UiInput
            v-if="draft.revision === 0"
            v-model="draft.id"
            :label="$t('instances.record')"
            :help="$t('instances.provisioned')"
            required
            pattern="[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}"
            :disabled="pending || vaultPending"
          />
          <UiButton
            v-if="draft.revision === 0 && !draft.id"
            variant="secondary"
            :disabled="pending"
            @click="execute('reserve')"
            >{{ $t("instances.reserve") }}</UiButton
          >
          <div class="studio-extension-stack studio-extension-columns">
            <template v-for="field in draft.fields" :key="field.name">
              <UiSelect
                v-if="field.type === 'Bool'"
                v-model="field.value"
                :options="booleanOptions"
                :disabled="pending"
                :label="field.name"
                required
              />
              <UiTextarea
                v-else-if="
                  field.type === 'String' || field.type === 'Option<String>'
                "
                v-model="field.value"
                :label="field.name"
                :help="field.type"
                :disabled="pending"
                rows="2"
                autosize
              />
              <UiInput
                v-else
                v-model="field.value"
                :label="field.name"
                :help="field.type"
                :disabled="pending"
              />
              <ExtensionReferencePicker
                v-if="referenceSymbol(field.type, context)"
                v-model="field.value"
                :release="release"
                :workspace-id="workspaceId"
                :symbol="referenceSymbol(field.type, context) ?? ''"
                :label="field.name"
                :disabled="pending"
                @denied="denied"
              />
            </template>
            <div
              v-for="role in draft.roles"
              :key="role.name"
              class="studio-extension-group"
            >
              <UiInput
                v-model="role.value"
                :required="role.minimum > 0"
                :label="role.name"
                :help="
                  $t('instances.participants', {
                    target: role.target,
                    min: role.minimum,
                    max: role.maximum ?? '∞',
                  })
                "
                :disabled="pending"
              />
              <ExtensionReferencePicker
                v-model="role.value"
                :release="release"
                :workspace-id="workspaceId"
                :symbol="role.target.split('::').at(-1) ?? ''"
                :label="role.name"
                :multiple="role.maximum !== 1"
                :disabled="pending"
                @denied="denied"
              />
            </div>
            <ExtensionAttachments
              v-if="context.documents"
              :key="draft.id"
              v-model:documents="draft.documents"
              v-model:transfer="draft.transfer"
              v-model:uploading="uploading"
              :context="context"
              :release="release"
              :symbol="symbol"
              :workspace-id="workspaceId"
              :pending="pending"
              :creating="draft.revision === 0"
              @denied="denied"
            />
          </div>
          <div class="flex flex-wrap gap-2">
            <UiButton
              type="submit"
              :loading="pending"
              :disabled="uploading || vaultPending"
              >{{ $t("instances.save") }}</UiButton
            >
            <UiButton
              variant="ghost"
              :disabled="pending || uploading || vaultPending"
              @click="cancel"
              >{{ $t("actions.cancel") }}</UiButton
            >
          </div>
        </form>
        <template v-else>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="studio-extension-description">
              {{
                $t("instances.limit", {
                  count: rows.length,
                  max: context.maxNodes,
                })
              }}
            </p>
            <UiButton :disabled="pending" @click="edit()">{{
              $t("instances.new")
            }}</UiButton>
          </div>
          <ExtensionInstanceTable
            :schema="schema"
            :rows="rows"
            :linked="linked"
            :documents="context.documents"
            :pending="pending"
            @edit="edit"
            @context="execute('context', $event)"
          />
          <template v-if="linked[0]">
            <div class="studio-extension-actions">
              <UiButton
                v-if="hasObservations"
                variant="secondary"
                :aria-expanded="tool === 'knowledge'"
                @click="tool = tool === 'knowledge' ? undefined : 'knowledge'"
                >{{ $t("knowledge.open") }}</UiButton
              >
              <UiButton
                variant="secondary"
                @click="tool = tool === 'question' ? undefined : 'question'"
                >{{ $t("instances.ask") }}</UiButton
              >
              <UiButton
                v-if="linked.some((row) => row.documents.length)"
                variant="secondary"
                @click="tool = tool === 'search' ? undefined : 'search'"
                >{{ $t("instances.search") }}</UiButton
              >
              <UiButton
                variant="secondary"
                @click="tool = tool === 'rank' ? undefined : 'rank'"
                >{{ $t("instances.associations") }}</UiButton
              >
              <UiButton
                v-if="
                  context.vault.length && !workspaceId.startsWith('project:')
                "
                variant="secondary"
                @click="tool = tool === 'vault' ? undefined : 'vault'"
                >{{ $t("instances.vault") }}</UiButton
              >
            </div>
            <ExtensionKnowledge
              v-if="hasObservations && tool === 'knowledge'"
              v-model:saved="savedProof"
              :root="linked[0]"
              :workspace-id="workspaceId"
              :release="release"
              @denied="denied"
            />
            <ExtensionQuestion
              v-if="tool === 'question'"
              :root="linked[0]"
              :context="context"
              :workspace-id="workspaceId"
              :release="release"
              @denied="denied"
            />
            <ExtensionContextSearch
              v-if="tool === 'search' || tool === 'rank'"
              :key="tool"
              :documents="tool === 'search'"
              :linked="linked"
              :release="release"
              :workspace-id="workspaceId"
              @denied="denied"
            />
            <ExtensionVault
              v-if="tool === 'vault'"
              :resource-id="linked[0].id"
              :workspace-id="workspaceId"
              :release="release"
              :slots="context.vault"
            />
          </template>
          <UiButton
            v-if="cursor"
            variant="secondary"
            :disabled="pending"
            @click="execute('more')"
            >{{ $t("instances.more") }}</UiButton
          >
        </template>
      </template>
    </div>
  </UiCard>
</template>

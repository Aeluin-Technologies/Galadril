<script setup lang="ts">
import type { BusinessContext, ExtensionRelease } from "~/utils/extension-ui";
import { usePluginInstances } from "~/composables/usePluginInstances";

const props = defineProps<{
  release: ExtensionRelease;
  context: BusinessContext;
}>();
const { t } = useI18n();
const {
  workspaceId,
  symbol,
  schema,
  rows,
  linked,
  cursor,
  draft,
  filter,
  value,
  pending,
  status,
  edit,
  execute,
} = usePluginInstances(props);
const symbols = computed(() =>
  [...props.context.roots, ...props.context.relations].map((name) => ({
    label: name,
    value: name,
  })),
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
const generate = () => {
  workspaceId.value = crypto.randomUUID();
};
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
        <UiInput
          v-model="workspaceId"
          class="min-w-0"
          :label="$t('instances.workspace')"
          :disabled="pending || !!draft"
          required
          pattern="[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}"
        />
        <UiButton
          variant="ghost"
          :disabled="pending || !!draft"
          @click="generate"
          >{{ $t("instances.generate") }}</UiButton
        >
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
        <form
          v-if="draft"
          class="studio-extension-stack"
          autocomplete="off"
          @submit.prevent="execute('save')"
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
            :disabled="pending"
          />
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
              <UiInput
                v-else
                v-model="field.value"
                :label="field.name"
                :help="field.type"
                :disabled="pending"
              />
            </template>
            <UiInput
              v-for="role in draft.roles"
              :key="role.name"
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
            <UiInput
              v-if="context.documents"
              v-model="draft.documents"
              :label="$t('instances.documents')"
              :help="$t('instances.ids')"
              :disabled="pending"
            />
          </div>
          <div class="flex flex-wrap gap-2">
            <UiButton type="submit" :loading="pending">{{
              $t("instances.save")
            }}</UiButton>
            <UiButton variant="ghost" :disabled="pending" @click="cancel">{{
              $t("actions.cancel")
            }}</UiButton>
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

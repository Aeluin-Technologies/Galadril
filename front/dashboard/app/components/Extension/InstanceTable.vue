<script setup lang="ts">
import { UiTable } from "@galadril/ui/components";
import type {
  InstanceSchema,
  InstanceRow,
  LinkedRecord,
} from "~/utils/plugin-instances";
import { orderPage } from "~/utils/plugin-instances";

const props = defineProps<{
  schema: InstanceSchema;
  rows: InstanceRow[];
  linked: LinkedRecord[];
  pending: boolean;
  documents: boolean;
}>();
const { t } = useI18n();
const sortField = ref("");
const orderOptions = computed(() => [
  { label: t("instances.record"), value: "" },
  ...props.schema.fields.map(({ name }) => ({ label: name, value: name })),
]);
const ordered = computed(() => orderPage(props.rows, sortField.value));
const emit = defineEmits<{
  edit: [row: InstanceRow];
  context: [row: InstanceRow];
}>();
</script>
<template>
  <p v-if="!rows.length">{{ $t("extensionUi.noResults") }}</p>
  <div v-else class="studio-extension-table">
    <UiSelect
      v-if="rows.length > 1 && schema.fields.length"
      v-model="sortField"
      :label="t('instances.pageOrder')"
      :options="orderOptions"
    />
    <UiTable :aria-label="schema.definition.symbol">
      <thead>
        <tr>
          <th scope="col">{{ $t("extensionUi.actions") }}</th>
          <th v-for="field in schema.fields" :key="field.name" scope="col">
            {{ field.name }}
          </th>
          <th v-for="role in schema.roles" :key="role.name" scope="col">
            {{ role.name }}
          </th>
          <th v-if="documents" scope="col">
            {{ $t("instances.documents") }}
          </th>
          <th scope="col">{{ $t("instances.record") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in ordered" :key="row.id">
          <td>
            <UiButton
              variant="ghost"
              :disabled="pending"
              @click="emit('edit', row)"
              >{{ $t("instances.edit") }}</UiButton
            >
            <UiButton
              v-if="schema.definition.kind === 'entity'"
              variant="ghost"
              :disabled="pending"
              @click="emit('context', row)"
              >{{ $t("instances.context") }}</UiButton
            >
          </td>
          <td v-for="field in row.fields" :key="field.name">
            <bdi>{{ field.value }}</bdi>
          </td>
          <td v-for="role in row.roles" :key="role.name">
            <bdi>{{ role.value }}</bdi>
          </td>
          <td v-if="documents">
            <ExtensionDocumentLinks :ids="row.documents" />
          </td>
          <td>
            <bdi>{{ row.id }}</bdi>
          </td>
        </tr>
      </tbody>
    </UiTable>
  </div>

  <section
    v-if="linked.length"
    class="studio-extension-group"
    aria-live="polite"
  >
    <h3 class="ui-heading-section">{{ $t("instances.context") }}</h3>
    <ul class="studio-extension-records">
      <li
        v-for="item in linked"
        :key="item.id"
        class="flex flex-wrap items-center gap-2"
      >
        <UiBadge>{{ item.symbol }}</UiBadge
        ><bdi class="studio-extension-identity">{{ item.id }}</bdi>
        <UiBadge>{{
          $t("instances.version", { revision: item.revision })
        }}</UiBadge>
        <ExtensionDocumentLinks :ids="item.documents" />
        <dl class="studio-extension-stack studio-extension-columns w-full">
          <div v-for="field in item.values" :key="field.name">
            <dt class="studio-extension-label">{{ field.name }}</dt>
            <dd class="studio-extension-value">
              <bdi>{{ field.value }}</bdi>
            </dd>
          </div>
        </dl>
      </li>
    </ul>
  </section>
</template>

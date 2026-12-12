<script setup lang="ts">
import { UiTable } from "@galadril/ui/components";
import type {
  ExtensionEntry,
  ExtensionScalar,
  ExtensionValues,
} from "~/utils/extension-ui";

defineOptions({ name: "ExtensionRecords" });

const props = defineProps<{
  entry: ExtensionEntry;
  rows: ExtensionValues[];
}>();
const emit = defineEmits<{ open: [row: ExtensionValues] }>();
const columns = computed(() =>
  props.entry.results.filter((field) => !field.hidden),
);
const { t } = useI18n();
const display = (raw: ExtensionValues[string] | undefined): string => {
  if (raw === undefined) return "";
  const value: ExtensionScalar = Array.isArray(raw) ? raw.join(", ") : raw;
  if (typeof value === "boolean")
    return t(value ? "extensionUi.yes" : "extensionUi.no");
  return String(value);
};
const openLabel = (row: ExtensionValues): string => {
  const name = columns.value
    .map((field) => display(row[field.id]))
    .find(Boolean);
  return name ? t("extensionUi.openNamed", { name }) : t("extensionUi.open");
};
</script>

<template>
  <p v-if="!rows.length" class="studio-extension-description">
    {{ $t("extensionUi.noResults") }}
  </p>
  <div v-else-if="entry.layout === 'table'" class="studio-extension-table">
    <UiTable :aria-label="entry.title">
      <thead>
        <tr>
          <th v-for="field in columns" :key="field.id" scope="col">
            <bdi>{{ field.label }}</bdi>
          </th>
          <th v-if="entry.target" scope="col">
            {{ $t("extensionUi.actions") }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, index) in rows" :key="index">
          <td v-for="field in columns" :key="field.id">
            <bdi>{{ display(row[field.id]) }}</bdi>
          </td>
          <td v-if="entry.target">
            <UiButton
              variant="ghost"
              :aria-label="openLabel(row)"
              @click="emit('open', row)"
            >
              {{ $t("extensionUi.open") }}
            </UiButton>
          </td>
        </tr>
      </tbody>
    </UiTable>
  </div>
  <ul
    v-else
    class="studio-extension-records"
    :class="entry.layout === 'cards' ? 'studio-extension-columns' : undefined"
  >
    <li v-for="(row, index) in rows" :key="index">
      <UiCard as="div">
        <dl class="studio-extension-record">
          <div v-for="field in columns" :key="field.id">
            <dt class="studio-extension-description">
              <bdi>{{ field.label }}</bdi>
            </dt>
            <dd class="studio-extension-value">
              <bdi>{{ display(row[field.id]) }}</bdi>
            </dd>
          </div>
        </dl>
        <template v-if="entry.target" #footer>
          <UiButton
            variant="ghost"
            :aria-label="openLabel(row)"
            @click="emit('open', row)"
          >
            {{ $t("extensionUi.open") }}
          </UiButton>
        </template>
      </UiCard>
    </li>
  </ul>
</template>

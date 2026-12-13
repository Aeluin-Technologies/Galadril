<script setup lang="ts">
import type { ExtensionRelease } from "~/utils/extension-ui";
import {
  parseInstances,
  parseInstanceSchema,
  type InstanceRow,
  type InstanceSchema,
  type DocumentTransfer,
} from "~/utils/plugin-instances";
import { exchange } from "~/utils/plugin-api";

const props = defineProps<{
  release: ExtensionRelease;
  workspaceId: string;
  symbol: string;
  label: string;
  multiple?: boolean;
  disabled: boolean;
  transfer?: boolean;
}>();
const emit = defineEmits<{ import: [pin: DocumentTransfer]; denied: [] }>();
const value = defineModel<string>({ required: true });
const { session } = useAccount();
const { releases } = useNuxtApp().$extensionUi;
const rows = shallowRef<InstanceRow[]>();
const schema = shallowRef<InstanceSchema>();
const pending = ref(false);
const after = ref<string>();
const request = new AbortController();
const clear = () => {
  request.abort();
  schema.value = undefined;
  rows.value = undefined;
};
onBeforeUnmount(clear);
onDeactivated(clear);

const load = async (more = false) => {
  if (props.disabled || pending.value) return;
  const user = session.value;
  const { release, symbol, workspaceId } = props;
  const context = release.frontend.businessContext;
  if (
    !user ||
    !context?.roots.includes(symbol) ||
    !releases.value.includes(release)
  ) {
    emit("denied");
    return;
  }
  pending.value = true;
  const { signal } = request;
  try {
    const scope = {
      workspaceId,
      tenant: user.tenant,
      subject: user.subject,
      installationId: release.installationId,
      symbol,
    };
    const definition = await exchange(release, scope, signal, {
      operation: "describe",
      symbol,
    });
    const next = parseInstanceSchema(definition, context, symbol);
    const payload = await exchange(release, scope, signal, {
      operation: "search",
      symbol,
      limit: Math.min(12, context.maxNodes),
      after: more ? after.value : undefined,
    });
    if (signal.aborted) return;
    const page = parseInstances(payload, context, scope, next);
    after.value =
      page.length === Math.min(12, context.maxNodes)
        ? page.at(-1)?.id
        : undefined;
    rows.value = props.transfer
      ? page.filter((row) => row.documents.length)
      : page;
    schema.value = next;
  } catch {
    if (!signal.aborted) emit("denied");
  } finally {
    pending.value = false;
  }
};
const choose = (row: InstanceRow, document?: string) => {
  if (
    !schema.value ||
    props.disabled ||
    pending.value ||
    !rows.value?.includes(row)
  )
    return;
  if (props.transfer) {
    if (!document || !row.documents.includes(document)) return;
    value.value = document;
    emit("import", {
      capability_id: props.release.capabilityId,
      version: props.release.version,
      revision: props.release.revision,
      definition: schema.value.definition,
      instance_id: row.id,
      expected_revision: row.revision,
    });
  } else if (props.multiple) {
    const ids = new Set(
      value.value
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    );
    ids.add(row.id);
    value.value = [...ids].join(", ");
  } else value.value = row.id;
  rows.value = undefined;
};
const caption = (row: InstanceRow) =>
  row.fields
    .filter((field) => field.value)
    .slice(0, 2)
    .map((field) => field.value.slice(0, 60))
    .join(" · ");
</script>
<template>
  <div class="studio-extension-group">
    <UiButton
      variant="secondary"
      :disabled="disabled"
      :loading="pending"
      @click="load()"
      >{{
        $t(transfer ? "instances.import" : "instances.choose", { name: label })
      }}</UiButton
    >
    <template v-if="rows">
      <p v-if="!rows.length" role="status">{{ $t("extensionUi.noResults") }}</p>
      <ul class="studio-extension-records">
        <li v-for="row in rows" :key="row.id" class="studio-extension-record">
          <bdi class="studio-extension-value">{{ caption(row) }}</bdi>
          <bdi class="studio-extension-identity">{{ row.id }}</bdi>
          <template v-if="transfer">
            <UiButton
              v-for="id in row.documents"
              :key="id"
              :disabled="disabled || pending"
              variant="ghost"
              @click="choose(row, id)"
              >{{ $t("instances.attach", { id }) }}</UiButton
            >
          </template>
          <UiButton
            v-else
            :disabled="disabled || pending"
            variant="ghost"
            @click="choose(row)"
            >{{ $t("instances.use", { name: label }) }}</UiButton
          >
        </li>
      </ul>
      <UiButton
        v-if="after"
        variant="secondary"
        :disabled="disabled || pending"
        @click="load(true)"
        >{{ $t("instances.more") }}</UiButton
      >
    </template>
  </div>
</template>

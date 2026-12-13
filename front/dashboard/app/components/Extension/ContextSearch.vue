<script setup lang="ts">
import type { ExtensionRelease } from "~/utils/extension-ui";
import {
  rankedContext,
  linkedPassages,
  type LinkedRecord,
} from "~/utils/plugin-instances";
import { pengoloRequest } from "~/utils/pengolo-api";
import { exchange } from "~/utils/plugin-api";
const props = defineProps<{
  release: ExtensionRelease;
  workspaceId: string;
  linked: LinkedRecord[];
  documents: boolean;
}>();
const emit = defineEmits<{ denied: [] }>();
const query = ref("");
const space = ref("");
const pending = ref(false);
const hits = shallowRef<LinkedRecord[]>();
const passages = shallowRef<ReturnType<typeof linkedPassages>>();
const request = new AbortController();
const reset = () => {
  hits.value = undefined;
  passages.value = undefined;
};
watch([query, space], reset);
onBeforeUnmount(() => request.abort());
onDeactivated(() => request.abort());

const search = async () => {
  const root = props.linked[0];
  if (!root || pending.value || !query.value.trim()) return;
  reset();
  pending.value = true;
  const { capabilityId, version, revision } = props.release;
  const signal = AbortSignal.any([request.signal, AbortSignal.timeout(35000)]);
  try {
    if (props.documents) {
      const result = await pengoloRequest<unknown>(
        "query LinkedDocuments($input:DocumentSearchInput!){documentSearch(input:$input){engine embeddingProfile warnings hits{file{id} sourceId sourceChecksum unitId start end page text eskgRefs{eventId entityId stateType}}}}",
        {
          input: {
            query: query.value,
            mode: "hipporag2",
            limit: 8,
            includeEskg: true,
            pluginContext: {
              capabilityId,
              version,
              revision,
              workspaceId: props.workspaceId,
              instanceId: root.id,
            },
          },
        },
        signal,
      );
      signal.throwIfAborted();
      passages.value = linkedPassages(result, props.linked);
    } else {
      const result = await exchange(props.release, props, signal, {
        operation: "graph_search",
        instance_id: root.id,
        query: query.value,
        space_ids: [space.value],
        limit: Math.min(props.linked.length, 16),
      });
      signal.throwIfAborted();
      hits.value = rankedContext(result, props.linked);
    }
  } catch {
    if (!request.signal.aborted) emit("denied");
  } finally {
    pending.value = false;
  }
};
</script>
<template>
  <form
    class="studio-extension-stack"
    autocomplete="off"
    @submit.prevent="search"
  >
    <UiInput
      v-model="query"
      :label="
        $t(documents ? 'instances.documentQuery' : 'instances.graphQuery')
      "
      :disabled="pending"
      required
      maxlength="2048"
    />
    <UiInput
      v-if="!documents"
      v-model="space"
      :label="$t('instances.space')"
      :disabled="pending"
      required
      maxlength="128"
    />
    <UiButton type="submit" :loading="pending">{{
      $t(documents ? "instances.hippo" : "instances.rank")
    }}</UiButton>
    <p v-if="hits?.length === 0 || passages?.hits.length === 0" role="status">
      {{ $t("extensionUi.noResults") }}
    </p>
    <ol v-if="hits?.length" class="studio-extension-records">
      <li
        v-for="(row, index) in hits"
        :key="row.id"
        class="studio-extension-value"
      >
        {{ index + 1 }} · {{ row.symbol }} · <bdi>{{ row.id }}</bdi>
      </li>
    </ol>
    <template v-if="passages">
      <p class="studio-extension-description">
        {{ passages.engine }} · {{ passages.profile }}
      </p>
      <UiAlert v-if="passages.warnings.length" tone="warning">{{
        $t("instances.partial")
      }}</UiAlert>
      <ol class="studio-extension-records">
        <li
          v-for="(hit, index) in passages.hits"
          :key="index"
          class="studio-extension-record"
        >
          <ExtensionDocumentLinks :ids="[hit.id]" />
          <p class="studio-extension-value">
            <bdi>{{ hit.text }}</bdi>
          </p>
          <p class="studio-extension-identity">
            <bdi>{{ hit.unit }}</bdi> · {{ hit.start }}–{{ hit.end }}
            <span v-if="hit.page !== null"
              >· {{ $t("instances.page", { page: hit.page }) }}</span
            >
            · <bdi>{{ hit.checksum }}</bdi>
          </p>
          <p
            v-for="event in hit.events"
            :key="event.id + event.entity"
            class="studio-extension-identity"
          >
            <bdi>{{ event.state }}</bdi> · <bdi>{{ event.id }}</bdi> ·
            <bdi>{{ event.entity }}</bdi>
          </p>
        </li>
      </ol>
    </template>
  </form>
</template>

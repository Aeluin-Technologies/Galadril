<script setup lang="ts">
import { simulationProjection } from "~/utils/analytics/definition";
import { isStudy } from "~/utils/boards/study";
import type {
  DashboardPage,
  DashboardTemplate,
  Definition,
  Widget,
} from "~/utils/analytics/index";
import { linkedFilters } from "~/utils/boards/context";
import { useOnboardingStore } from "~/stores/useOnboarding";

const props = defineProps<{ id?: string; revision?: string }>();
const { t } = useI18n();
const onboarding = useOnboardingStore();
const api = useAnalyticalApi();
const board = useAnalyticalBoard(),
  peer = useAnalyticalBoard();
const {
  stored,
  definition,
  snapshot,
  shared,
  busy,
  message,
  filters,
  collections,
  version,
  dirty,
} = board;
const { definition: second, snapshot: other, filters: linked } = peer;
const entries = shallowRef<DashboardPage["items"]>([]);
const after = ref<string | null>(null);
const templates = shallowRef<Awaited<ReturnType<typeof api.templates>>>([]);
const listing = ref(false),
  listFailed = ref(false);
const view = ref("view"),
  intent = ref("auto");
const editing = computed(() => view.value === "edit");
const dialog = shallowRef<{
  template?: DashboardTemplate;
  widget?: Widget;
  add?: boolean;
}>();
const inference = ref(false),
  peerId = ref("");
const incoming = computed(() =>
  definition.value && snapshot.value && second.value
    ? linkedFilters(
        second.value,
        definition.value,
        snapshot.value,
        linked.value,
        other.value,
      )
    : [],
);
const outgoing = computed(() =>
  second.value && other.value && definition.value
    ? linkedFilters(
        definition.value,
        second.value,
        other.value,
        filters.value,
        snapshot.value,
      )
    : [],
);
const listingItems = computed(() =>
  entries.value
    .filter((item) => item.id !== stored.value?.id)
    .map((item) => ({ label: item.title, value: item.id })),
);
const historyLink = computed(() =>
  stored.value
    ? {
        path: "/analytics",
        query: { id: stored.value.id, revision: stored.value.revision },
      }
    : undefined,
);
const list = async (more = false) => {
  if (listing.value) return;
  listing.value = true;
  listFailed.value = false;
  try {
    const result = await api.list(more ? after.value : null);
    entries.value = more ? [...entries.value, ...result.items] : result.items;
    after.value = result.after;
  } catch {
    listFailed.value = true;
    entries.value = [];
  } finally {
    listing.value = false;
  }
};
const openPeer = async (value: string | undefined) => {
  peer.clear();
  peerId.value = value ?? "";
  if (value) await peer.open(value);
};
const apply = async (next: Definition) => {
  await board.apply(next);
  if (definition.value && !message.value) {
    dialog.value = undefined;
    view.value = "edit";
  }
};
const save = async (copy: boolean) => {
  await board.save(copy);
  if (message.value === "saved") {
    onboarding.setStepCompleted("dashboard");
    void list();
  }
};
const reset = () => {
  filters.value = [];
  linked.value = [];
};
const refresh = async () => {
  if (!definition.value || dialog.value || inference.value || busy.value)
    return;
  await Promise.all([board.refresh(), peer.refresh()]);
};
const failed = () => {
  const code = message.value === "saveFailed" ? "saveFailed" : "failed";
  api.cancel();
  board.clear();
  peer.clear();
  templates.value = [];
  entries.value = [];
  inference.value = false;
  dialog.value = undefined;
  message.value = code;
};
watch([message, peer.message], () => {
  if (
    (["failed", "saveFailed"].includes(message.value) &&
      (second.value || entries.value.length || dialog.value)) ||
    peer.message.value === "failed"
  )
    failed();
});
let timer: ReturnType<typeof setInterval> | undefined;
onMounted(() => {
  void list();
  if (props.id) void board.open(props.id, props.revision);
  else
    void api
      .templates()
      .then((value) => {
        templates.value = value;
      })
      .catch(() => {
        templates.value = [];
      });
  timer = setInterval(() => {
    if (!document.hidden) void refresh();
  }, 60000);
});
onBeforeUnmount(() => {
  clearInterval(timer);
  board.clear();
  peer.clear();
});
</script>
<template>
  <div class="grid min-w-0 gap-4 p-4 md:p-6">
    <UiPageHeader
      :title="definition?.title ?? t('analytics.title')"
      :description="definition ? undefined : t('analytics.intro')"
    >
      <template #actions>
        <template v-if="definition">
          <NuxtLink
            v-if="id"
            class="cds--btn cds--btn--ghost"
            to="/analytics"
            >{{ t("analytics.title") }}</NuxtLink
          >
          <UiButton
            v-else
            variant="ghost"
            @click="
              board.clear();
              peer.clear();
              void list();
            "
            >{{ t("analytics.title") }}</UiButton
          >
          <UiButton variant="secondary" :disabled="busy" :action="refresh">{{
            t("analytics.refresh")
          }}</UiButton>
          <UiButton
            v-if="!stored || stored.owned"
            :disabled="busy"
            :action="() => save(false)"
            >{{ t("analytics.save") }}</UiButton
          >
          <UiButton
            v-if="stored"
            variant="secondary"
            :disabled="busy"
            :action="() => save(true)"
            >{{ t("analytics.copy") }}</UiButton
          >
        </template>
        <UiButton v-else :disabled="busy" @click="dialog = {}">{{
          t("analytics.new")
        }}</UiButton>
      </template>
    </UiPageHeader>
    <UiAlert
      v-if="message"
      :tone="
        [
          'failed',
          'saveFailed',
          'conflict',
          'invalid',
          'invalidState',
        ].includes(message)
          ? 'danger'
          : 'info'
      "
      >{{ t("analytics." + message) }}</UiAlert
    >
    <p v-if="busy || listing" role="status">{{ t("analytics.loading") }}</p>
    <p v-if="listFailed" role="alert">{{ t("analytics.failed") }}</p>
    <template v-if="definition && snapshot">
      <template v-for="source in definition.sources" :key="source.id">
        <NuxtLink
          v-if="
            source.input.kind === 'pipeline' &&
            simulationProjection(source.input.fields)
          "
          class="break-all underline"
          :to="{
            path: '/analytics',
            query: {
              pipeline: source.input.pipeline,
              step: source.input.step,
              run: source.input.run,
            },
          }"
        >
          {{ t("scenario.title") }} · {{ source.label }} ·
          {{ source.input.run.slice(0, 12) }}
        </NuxtLink>
      </template>
      <div class="grid min-w-0 items-center gap-3 md:grid-cols-2">
        <UiTabs
          v-model="view"
          :label="t('analytics.mode')"
          :options="
            ['view', 'edit'].map((value) => ({
              value,
              label: t('analytics.' + value),
            }))
          "
        />
        <div
          class="flex flex-wrap items-center justify-start gap-2 md:justify-end"
        >
          <UiBadge v-if="dirty">{{ t("analytics.dirty") }}</UiBadge>
          <UiBadge v-if="stored">{{
            t(stored.shared ? "analytics.shared" : "analytics.private")
          }}</UiBadge>
          <template v-if="editing">
            <UiButton variant="secondary" @click="dialog = {}">{{
              t("analytics.editor")
            }}</UiButton>
            <UiButton
              :disabled="definition.widgets.length >= 24"
              @click="dialog = { add: true }"
              >{{ t("analytics.addWidget") }}</UiButton
            >
          </template>
          <UiButton
            v-else
            :disabled="
              busy ||
              definition.sources.every(
                (source) => source.input.kind === 'causal',
              )
            "
            variant="secondary"
            @click="inference = true"
            >{{ t("analytics.inference") }}</UiButton
          >
        </div>
      </div>
      <div class="flex flex-wrap items-start gap-4">
        <details class="min-w-0 flex-1">
          <summary class="cursor-pointer text-sm">
            {{ t("analytics.provenance") }}
          </summary>
          <div class="mt-2 grid gap-2 bg-layer p-4">
            <p class="break-all">
              {{ t("analytics.snapshot") }} · {{ snapshot.snapshot }}
            </p>
            <p
              v-for="source in definition.sources"
              :key="source.id"
              class="break-all text-sm"
            >
              {{ source.label }} · {{ source.grain }} ·
              {{ snapshot.sources[source.id]?.symbol }} ·
              {{ snapshot.sources[source.id]?.revision }} ·
              {{ snapshot.sources[source.id]?.generation }} ·
              {{
                t("analytics.visual.records", {
                  n: snapshot.sources[source.id]?.rows.length ?? 0,
                })
              }}
            </p>
            <template v-if="stored">
              <p class="break-all">
                {{ t("analytics.revision") }} · {{ stored.revision }}
              </p>
              <div class="flex flex-wrap gap-3">
                <NuxtLink
                  v-if="historyLink"
                  class="cds--link"
                  :to="historyLink"
                  >{{ t("analytics.permalink") }}</NuxtLink
                >
                <NuxtLink
                  v-if="stored.previous"
                  class="cds--link"
                  :to="{
                    path: '/analytics',
                    query: { id: stored.id, revision: stored.previous },
                  }"
                  >{{ t("analytics.previous") }}</NuxtLink
                >
                <NuxtLink
                  class="cds--link"
                  :to="{ path: '/analytics', query: { id: stored.id } }"
                  >{{ t("analytics.latest") }}</NuxtLink
                >
              </div>
            </template>
            <UiCheckbox
              v-if="!stored || stored.owned"
              v-model="shared"
              :label="t('analytics.share')"
              :help="t('analytics.shareHelp')"
            />
          </div>
        </details>
        <div v-if="listingItems.length" class="min-w-0 flex-1">
          <UiSelect
            :label="t('analytics.link')"
            :model-value="peerId"
            :options="[
              { value: '', label: t('analytics.none') },
              ...listingItems,
            ]"
            @update:model-value="openPeer"
          />
          <p v-if="second" class="text-sm text-muted">
            {{
              t(
                second.group && second.group === definition.group
                  ? "analytics.linked"
                  : "analytics.unlinked",
              )
            }}
          </p>
        </div>
      </div>
      <AnalyticsSelectors
        :key="version"
        v-model="filters"
        v-model:intent="intent"
        :definition="definition"
        :snapshot="snapshot"
        :collections="collections"
        @collect="board.collect"
        @restore="board.restore"
        @remove="collections = collections.filter((item) => item.id !== $event)"
      />
      <AnalyticsStudy
        v-if="isStudy(definition)"
        :snapshot="snapshot"
        :definition="definition"
        :filters="[...filters, ...incoming]"
      />
      <AnalyticsCanvas
        :key="'main' + version"
        v-model="filters"
        :definition="definition"
        :snapshot="snapshot"
        :external="incoming"
        :intent="intent"
        :editing="editing"
        @revise="board.revise"
        @configure="dialog = { widget: $event }"
      />
      <template v-if="second && other">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h2 class="ui-heading-section">{{ second.title }}</h2>
          <UiButton variant="ghost" @click="reset">{{
            t("analytics.clearBoth")
          }}</UiButton>
        </div>
        <AnalyticsSelectors
          v-model="linked"
          v-model:intent="intent"
          :definition="second"
          :snapshot="other"
          :collections="peer.collections.value"
          @collect="peer.collect"
          @restore="peer.restore"
          @remove="
            peer.collections.value = peer.collections.value.filter(
              (item) => item.id !== $event,
            )
          "
        />
        <AnalyticsCanvas
          v-model="linked"
          :definition="second"
          :snapshot="other"
          :external="outgoing"
          :intent="intent"
          :editing="false"
          @revise="peer.revise"
        />
      </template>
      <AnalyticsInference
        v-if="inference"
        :definition="definition"
        :snapshot="snapshot"
        :filters="[...filters, ...incoming]"
        @close="inference = false"
        @failed="failed"
      />
    </template>
    <template v-else-if="!busy">
      <ScenarioOpen />
      <AnalyticsOpenStudy @open="board.apply" />
      <section class="grid min-w-0 gap-3">
        <h2 class="ui-heading-section">{{ t("analytics.recent") }}</h2>
        <p v-if="!listing && !entries.length">{{ t("analytics.empty") }}</p>
        <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <NuxtLink
            v-for="item in entries"
            :key="item.id"
            class="grid min-w-0 gap-4 bg-layer p-4 hover:bg-surface-muted focus-visible:outline focus-visible:outline-focus"
            :to="{ path: '/analytics', query: { id: item.id } }"
          >
            <span class="ui-heading-section break-words">{{ item.title }}</span>
            <span class="text-sm text-muted"
              >{{ t(item.shared ? "analytics.shared" : "analytics.private") }} ·
              {{ item.revision.slice(0, 12) }}</span
            >
          </NuxtLink>
        </div>
        <UiButton v-if="after" variant="ghost" :action="() => list(true)">{{
          t("analytics.more")
        }}</UiButton>
      </section>
      <section v-if="templates.length" class="grid gap-3">
        <h2 class="ui-heading-section">{{ t("analytics.templates") }}</h2>
        <div class="flex flex-wrap gap-2">
          <UiButton
            v-for="(item, index) in templates"
            :key="index"
            variant="secondary"
            @click="dialog = { template: item.definition }"
            >{{ item.definition.title }} · {{ item.provider }}
            {{ item.version }}</UiButton
          >
        </div>
      </section>
    </template>
    <AnalyticsEditor
      v-if="dialog"
      :definition="definition"
      :template="dialog.template"
      :widget="dialog.widget"
      :add="dialog.add"
      :busy="busy"
      :failed="message === 'failed'"
      @close="dialog = undefined"
      @apply="apply"
    />
  </div>
</template>

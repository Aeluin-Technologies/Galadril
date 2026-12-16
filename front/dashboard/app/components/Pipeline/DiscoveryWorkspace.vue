<script setup lang="ts">
import { discoveryHistory, type PartitionReport } from "~/utils/partition";

const props = defineProps<{
  pipeline: string;
  step: string;
  revision?: string | null;
  dashboard?: boolean;
  model?: string;
  version?: string;
}>();
const emit = defineEmits<{
  inspect: [report: PartitionReport, node: string, replay: boolean];
}>();
const { t, locale } = useI18n();
const catalog = usePipelineCatalog();
const open = ref(false);
const groups = shallowRef<ReturnType<typeof discoveryHistory>>([]);
const state = ref<"loading" | "failed" | "ready">("loading");
const search = ref("");
const filter = ref("all");
const selection = ref("");
const run = ref("");
const page = ref(0);
const size = 6;
const statuses = [
  "all",
  "active",
  "opened",
  "reevaluated",
  "resolved",
  "reopened",
  "inactive",
];
const matches = computed(() => {
  const query = search.value.trim().toLowerCase();
  return groups.value.filter(
    ({ latest: { finding, report, discovery, status } }) => {
      if (
        filter.value === "active"
          ? !finding.active
          : filter.value !== "all" && filter.value !== status
      )
        return false;
      return (
        !query ||
        [
          finding.phenomenon,
          ...finding.scope,
          discovery.series,
          report.model,
          report.revision,
        ].some((item) => item.toLowerCase().includes(query))
      );
    },
  );
});
const visible = computed(() =>
  matches.value.slice(page.value * size, (page.value + 1) * size),
);
const selected = computed(
  () =>
    visible.value.find((item) => item.id === selection.value) ??
    visible.value[0],
);
const current = computed(
  () =>
    selected.value?.events.find((item) => item.report.run === run.value) ??
    selected.value?.latest,
);
const formatter = computed(
  () =>
    new Intl.DateTimeFormat(locale.value, {
      dateStyle: "medium",
      timeStyle: "medium",
    }),
);
const reset = () => {
  page.value = 0;
  selection.value = "";
  run.value = "";
};
watch([filter, search], reset);
watch(page, () => {
  selection.value = "";
  run.value = "";
});
let epoch = 0;
const clear = () => {
  epoch++;
  catalog.cancel();
  groups.value = [];
  open.value = false;
  filter.value = "all";
  search.value = "";
  reset();
};
const load = async () => {
  clear();
  const ticket = epoch;
  open.value = true;
  state.value = "loading";
  try {
    const rows = await catalog.discoveryHistory(props.pipeline, props.step);
    if (ticket !== epoch) return;
    groups.value = discoveryHistory(rows, props.pipeline, props.step);
    state.value = "ready";
  } catch {
    if (ticket === epoch) state.value = "failed";
  }
};
const inspect = (replay: boolean) => {
  const event = current.value;
  if (!event) return;
  clear();
  emit("inspect", event.report, event.finding.node, replay);
};
watch(
  () => [
    props.pipeline,
    props.step,
    props.revision,
    props.model,
    props.version,
  ],
  clear,
);
onMounted(() => window.addEventListener("pengolo-access-invalidated", clear));
onDeactivated(clear);
onBeforeUnmount(() => {
  clear();
  window.removeEventListener("pengolo-access-invalidated", clear);
});
</script>
<template>
  <UiButton variant="secondary" :action="load">{{
    t("pipeline.discovery.explore")
  }}</UiButton>
  <UiDialog
    v-if="open"
    :open="open"
    presentation="tearsheet"
    :title="t('pipeline.discovery.title')"
    :description="t('pipeline.discovery.window', { pipeline, step })"
    :close-label="t('pipeline.discovery.close')"
    @close="clear"
  >
    <div class="grid min-w-0 gap-4 p-4 md:p-6">
      <p v-if="state !== 'ready'" role="status">
        {{ t("pipeline.partition." + state) }}
      </p>
      <p v-else-if="!groups.length" role="status">
        {{ t("pipeline.discovery.empty") }}
      </p>
      <template v-else>
        <div class="grid gap-3 md:grid-cols-2">
          <UiInput
            v-model="search"
            type="search"
            :label="t('pipeline.discovery.search')"
          />
          <UiSelect
            v-model="filter"
            :options="
              statuses.map((value) => ({
                value,
                label: t('pipeline.discovery.' + value),
              }))
            "
            :label="t('pipeline.discovery.status')"
          />
        </div>
        <div class="grid items-start gap-6 md:grid-cols-3">
          <section class="grid min-w-0 gap-2">
            <p class="text-sm text-muted" role="status">
              {{
                t("pipeline.discovery.count", {
                  n: matches.length,
                  total: groups.length,
                })
              }}
            </p>
            <div
              v-for="{ id, latest, events } in visible"
              :key="id"
              class="grid gap-1 border-t border-layer-border pt-2"
            >
              <UiButton
                :variant="id === selected?.id ? 'secondary' : 'ghost'"
                align="start"
                :aria-pressed="id === selected?.id"
                @click="
                  selection = id;
                  run = '';
                "
                >{{ latest.finding.phenomenon }}</UiButton
              >
              <p class="break-words text-sm">
                {{ latest.discovery.series }} ·
                {{
                  latest.finding.scope.join(" › ") ||
                  t("pipeline.partition.root")
                }}
              </p>
              <p class="text-xs text-muted">
                {{ t("pipeline.discovery." + latest.status) }} ·
                {{ t("pipeline.discovery.observations", { n: events.length }) }}
              </p>
            </div>
            <div
              v-if="matches.length > size"
              class="flex flex-wrap items-center justify-between gap-2"
            >
              <UiButton
                variant="ghost"
                size="sm"
                :disabled="page === 0"
                @click="page--"
                >{{ t("pipeline.discovery.previous") }}</UiButton
              >
              <span
                >{{ page + 1 }} / {{ Math.ceil(matches.length / size) }}</span
              >
              <UiButton
                variant="ghost"
                size="sm"
                :disabled="(page + 1) * size >= matches.length"
                @click="page++"
                >{{ t("pipeline.discovery.next") }}</UiButton
              >
            </div>
          </section>
          <section
            v-if="current && selected"
            class="grid min-w-0 gap-4 break-words md:col-span-2"
            aria-live="polite"
          >
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="ui-heading-section">
                {{ current.finding.phenomenon }}
              </h3>
              <UiBadge :tone="current.finding.active ? 'info' : 'neutral'">{{
                t("pipeline.discovery." + current.status)
              }}</UiBadge>
              <UiBadge>{{
                t("pipeline.discovery." + current.finding.kind)
              }}</UiBadge>
            </div>
            <UiSelect
              :model-value="current.report.run"
              :label="t('pipeline.discovery.timeline')"
              :options="
                selected.events.map((event) => ({
                  value: event.report.run,
                  label: [
                    formatter.format(event.date),
                    t('pipeline.discovery.' + event.status),
                    event.report.run.slice(0, 8),
                  ].join(' · '),
                }))
              "
              @update:model-value="run = $event ?? ''"
            />
            <PipelineDiscoveryEvidence
              :discovery="current.discovery"
              :finding="current.finding"
            />
            <details>
              <summary class="cursor-pointer">
                {{ t("pipeline.discovery.provenance") }}
              </summary>
              <p class="break-all">
                {{ current.report.model }} · {{ current.report.version }}
              </p>
              <p class="break-all">
                {{ current.report.generation }} · {{ current.report.revision }}
              </p>
              <p class="break-all">
                {{ t("pipeline.discovery.run") }} · {{ current.report.run }}
              </p>
              <p class="break-all">
                {{ t("pipeline.discovery.event") }} · {{ current.report.event }}
              </p>
              <p class="break-all">
                {{ t("pipeline.discovery.digest") }} · {{ current.report.data }}
              </p>
              <p class="break-all">
                {{ t("pipeline.discovery.key") }} · {{ current.finding.key }}
              </p>
            </details>
          </section>
        </div>
      </template>
    </div>
    <template #footer>
      <UiButton
        v-if="
          current &&
          (dashboard ||
            (model === current.report.model &&
              version === current.report.version))
        "
        variant="secondary"
        @click="inspect(false)"
        >{{ t("pipeline.discovery.inspect") }}</UiButton
      >
      <UiButton
        v-if="current && !dashboard && revision === current.report.revision"
        @click="inspect(true)"
        >{{ t("pipeline.discovery.prepare") }}</UiButton
      >
    </template>
  </UiDialog>
</template>

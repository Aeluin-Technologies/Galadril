<script setup lang="ts">
import { company } from "~/data/company";
import MeasureChart from "../../../components/analytics/MeasureChart.vue";
import SiteMap from "../../../components/analytics/SiteMap.vue";
import PivotTable from "../../../components/analytics/PivotTable.vue";
import WidgetInspector from "../../../components/analytics/WidgetInspector.vue";
import { useSalesSelection } from "../../../components/analytics/useSalesSelection";
import {
  dashboardWidget,
  dashboards,
  definitionJson,
  observationsBySource,
  snapshotWidgets,
} from "../../../components/analytics/dashboard-definitions";
import {
  aggregateSales,
  filterSales,
  formatMeasure,
  widgetNames,
  type WidgetDefinition,
  type WidgetKind,
} from "../../../components/analytics/model";

definePageMeta({ key: (route) => route.path });

interface Revision {
  number: number;
  label: string;
  widgets: WidgetDefinition[];
}

const route = useRoute();
const dashboard = dashboards.find(({ id }) => id === route.params.id);
const initial = dashboard?.widgets ?? [];
const revisionOne = initial.slice(0, -1);
const revisions = useState<Revision[]>(
  `demo-dashboard-revisions-${dashboard?.id ?? "missing"}`,
  () => [
    {
      number: 1,
      label: "Initial draft",
      widgets: snapshotWidgets(revisionOne),
    },
    {
      number: 2,
      label: "Added detail view",
      widgets: snapshotWidgets(initial),
    },
  ],
);
const widgets = useState<WidgetDefinition[]>(
  `demo-dashboard-widgets-${dashboard?.id ?? "missing"}`,
  () => snapshotWidgets(initial),
);
const published = useState(
  `demo-dashboard-publication-${dashboard?.id ?? "missing"}`,
  () => 2,
);

const mode = ref<"view" | "build">("view");
const modeOptions = [
  { value: "view", label: "View mode" },
  { value: "build", label: "Build mode" },
] as const;
const selectMode = (value: string) => {
  const option = modeOptions.find((entry) => entry.value === value);
  if (option) mode.value = option.value;
};
const auxiliary = ref<"definition" | "history" | null>(null);
const detailAnchor = useId();
const library = ref(false);
const inspection = ref(false);
const inspectedId = ref("");
const inspected = computed(() =>
  widgets.value.find(({ id }) => id === inspectedId.value),
);
const comparedRevision = ref(1);
const baseline = computed(() =>
  revisions.value.find(({ number }) => number === comparedRevision.value),
);
const notice = ref("");
const { selection, select, clear, collection, restoreCollection, active } =
  useSalesSelection();
const filteredSources = computed(() => ({
  "sales-ledger": filterSales(
    observationsBySource["sales-ledger"],
    selection.value,
  ),
  "shipment-register": filterSales(
    observationsBySource["shipment-register"],
    selection.value,
  ),
}));
const widgetRecords = (widget: WidgetDefinition) =>
  (widget.linkSelection ? filteredSources.value : observationsBySource)[
    widget.source
  ];
const activeSite = computed(() =>
  typeof route.query.site === "string"
    ? company.sites.find(({ id }) => id === route.query.site)
    : undefined,
);
watch(
  activeSite,
  (site) => {
    if (site) selection.value = { ...selection.value, siteIds: [site.id] };
  },
  { immediate: true },
);

const definition = computed(() =>
  definitionJson(dashboard?.id ?? "", widgets.value),
);
const latest = computed(() => revisions.value.at(-1));
const dirty = computed(
  () =>
    latest.value &&
    definition.value !==
      definitionJson(dashboard?.id ?? "", latest.value.widgets),
);
const history = computed(() => [...revisions.value].reverse());
const compare = computed(() => {
  if (!baseline.value) return [];
  const previous = new Map(
    baseline.value.widgets.map((widget) => [widget.id, widget]),
  );
  const current = new Map(widgets.value.map((widget) => [widget.id, widget]));
  return [...new Set([...previous.keys(), ...current.keys()])].flatMap((id) => {
    const before = previous.get(id);
    const after = current.get(id);
    if (!before && after) return [{ id, title: after.title, action: "Added" }];
    if (before && !after)
      return [{ id, title: before.title, action: "Removed" }];
    if (before && after && JSON.stringify(before) !== JSON.stringify(after))
      return [{ id, title: after.title, action: "Changed" }];
    return [];
  });
});

const widgetKinds: readonly WidgetKind[] = ["metric", "chart", "pivot", "map"];
const nextWidget = useState(
  `demo-dashboard-widget-count-${dashboard?.id ?? "missing"}`,
  () => 1,
);
const addWidget = (kind: WidgetKind) => {
  const id = `custom-${nextWidget.value++}`;
  widgets.value = [
    ...widgets.value,
    dashboardWidget(id, widgetNames[kind], kind),
  ];
  library.value = false;
  notice.value = `${widgetNames[kind]} added to the draft.`;
};
const moveWidget = (index: number, step: number) => {
  const widget = widgets.value[index];
  const target = index + step;
  if (!widget || target < 0 || target >= widgets.value.length) return;
  const reordered = widgets.value.filter(({ id }) => id !== widget.id);
  reordered.splice(target, 0, widget);
  widgets.value = reordered;
  notice.value = `${widget.title} moved to position ${target + 1}.`;
};
const removeWidget = (widget: WidgetDefinition) => {
  widgets.value = widgets.value.filter(({ id }) => id !== widget.id);
  notice.value = `${widget.title} removed from the draft.`;
};
const configure = (widget: WidgetDefinition) => {
  inspectedId.value = widget.id;
  inspection.value = true;
};
const updateWidget = (configured: WidgetDefinition) => {
  widgets.value = widgets.value.map((widget) =>
    widget.id === configured.id ? configured : widget,
  );
  notice.value = `${configured.title} updated.`;
};
const saveRevision = () => {
  if (!latest.value || !dirty.value || !widgets.value.length) return;
  const number = latest.value.number + 1;
  revisions.value = [
    ...revisions.value,
    {
      number,
      label: "Saved in this demo session",
      widgets: snapshotWidgets(widgets.value),
    },
  ];
  notice.value = `Revision ${number} saved locally.`;
};
const publishDemo = () => {
  if (!latest.value || dirty.value) return;
  published.value = latest.value.number;
  notice.value = `Revision ${published.value} marked as published in this demo session.`;
};
const selectedKeys = (widget: WidgetDefinition): readonly string[] => {
  if (!widget.linkSelection) return [];
  if (widget.dimension === "site") return selection.value.siteIds;
  if (widget.dimension === "product") return selection.value.productIds;
  return selection.value.month ? [selection.value.month] : [];
};
const downloadDefinition = () => {
  const url = URL.createObjectURL(
    new Blob([definition.value], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = `${dashboard?.id ?? "dashboard"}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
};
</script>

<template>
  <div v-if="dashboard" class="grid min-w-0 gap-6">
    <UiPageHeader
      :title="dashboard.title"
      eyebrow="Analyze / Dashboards"
      :description="dashboard.description"
    >
      <template #actions>
        <NuxtLink
          class="text-primary-foreground underline"
          to="/analyze/dashboards"
          >All dashboards</NuxtLink
        >
        <UiButton
          v-if="mode === 'build'"
          variant="secondary"
          :disabled="!dirty || !widgets.length"
          @click="saveRevision"
          >Save local revision</UiButton
        >
      </template>
    </UiPageHeader>

    <div
      class="grid min-w-0 items-center gap-x-4 gap-y-2 border-b border-border md:grid-cols-[minmax(0,1fr)_auto]"
    >
      <UiTabs
        :model-value="mode"
        :options="modeOptions"
        label="Dashboard mode"
        @update:model-value="selectMode"
      />
      <div
        role="group"
        aria-label="Dashboard tools"
        class="flex flex-wrap gap-1"
      >
        <UiButton
          variant="ghost"
          :aria-expanded="auxiliary === 'definition'"
          :aria-controls="auxiliary === 'definition' ? detailAnchor : undefined"
          @click="auxiliary = auxiliary === 'definition' ? null : 'definition'"
          >Definition</UiButton
        >
        <UiButton
          variant="ghost"
          :aria-expanded="auxiliary === 'history'"
          :aria-controls="auxiliary === 'history' ? detailAnchor : undefined"
          @click="auxiliary = auxiliary === 'history' ? null : 'history'"
          >Revision history</UiButton
        >
        <UiButton v-if="mode === 'build'" @click="library = true"
          >Add widget</UiButton
        >
      </div>
    </div>

    <p class="text-ui-meta text-muted">
      {{ dashboard.domain }} · Revision {{ latest?.number }} · Published in
      demo: r{{ published }}<span v-if="dirty"> · Unsaved draft</span>
      <span v-if="activeSite"> · Opened from {{ activeSite.name }}</span>
    </p>
    <p
      v-if="notice"
      role="status"
      class="border-l-2 border-primary bg-surface p-3 text-ui"
    >
      {{ notice }}
    </p>

    <UiCard
      v-if="auxiliary === 'definition'"
      :id="detailAnchor"
      title="Dashboard definition"
      description="This JSON reflects the current layout and data bindings."
    >
      <template #actions
        ><UiButton variant="secondary" size="sm" @click="downloadDefinition"
          >Download JSON</UiButton
        ></template
      >
      <pre
        class="max-h-80 overflow-auto bg-surface-muted p-4 font-mono text-ui-meta"
        >{{ definition }}</pre>
    </UiCard>
    <UiCard
      v-if="auxiliary === 'history'"
      :id="detailAnchor"
      title="Revision history"
      description="Compare a saved local revision with the current draft."
    >
      <template #actions>
        <UiButton
          variant="secondary"
          size="sm"
          :disabled="Boolean(dirty) || latest?.number === published"
          @click="publishDemo"
          >Publish demo revision</UiButton
        >
      </template>
      <div class="grid gap-4 md:grid-cols-[minmax(12rem,1fr)_2fr]">
        <ul class="divide-y divide-border border-y border-border">
          <li v-for="revision in history" :key="revision.number" class="py-2">
            <UiButton
              variant="ghost"
              size="sm"
              :aria-pressed="comparedRevision === revision.number"
              @click="comparedRevision = revision.number"
              >Revision {{ revision.number }}</UiButton
            >
            <p class="px-3 text-ui-meta text-muted">{{ revision.label }}</p>
          </li>
        </ul>
        <section :aria-label="`Compare against revision ${comparedRevision}`">
          <h3 class="mb-2 text-ui font-semibold">
            Widget changes since revision {{ comparedRevision }}
          </h3>
          <p v-if="!compare.length" class="text-ui text-muted">
            The current definition matches this revision.
          </p>
          <ul v-else class="divide-y divide-border">
            <li
              v-for="change in compare"
              :key="change.id"
              class="flex items-center justify-between gap-4 py-2 text-ui"
            >
              {{ change.title }}
              <UiBadge
                :tone="
                  change.action === 'Added'
                    ? 'success'
                    : change.action === 'Removed'
                      ? 'danger'
                      : 'info'
                "
                >{{ change.action }}</UiBadge
              >
            </li>
          </ul>
          <details v-if="baseline" class="mt-4">
            <summary class="cursor-pointer text-primary-foreground">
              View saved definition
            </summary>
            <pre
              class="mt-3 max-h-56 overflow-auto bg-surface-muted p-3 font-mono text-ui-meta"
              >{{ definitionJson(dashboard.id, baseline.widgets) }}</pre>
          </details>
        </section>
      </div>
    </UiCard>

    <div
      class="flex flex-wrap items-center gap-3 border-b border-border pb-3 text-ui"
      aria-label="Linked filters"
    >
      <NuxtLink
        to="/analyze/analytics"
        class="text-primary-foreground underline"
        >Configure shared filters</NuxtLink
      >
      <UiButton variant="ghost" size="sm" :disabled="!active" @click="clear"
        >Clear linked filters</UiButton
      >
      <UiButton
        v-if="collection"
        variant="ghost"
        size="sm"
        @click="restoreCollection"
        >Use saved selection</UiButton
      >
    </div>

    <UiEmptyState
      v-if="!widgets.length"
      title="No widgets in this dashboard"
      description="Add a visualization to start building."
    />
    <div
      v-else
      class="grid min-w-0 items-start gap-4 lg:grid-cols-2"
      aria-label="Dashboard canvas"
    >
      <UiCard
        v-for="(widget, index) in widgets"
        :key="widget.id"
        :title="widget.title"
        :class="{ 'lg:col-span-2': widget.width === 'full' }"
      >
        <template v-if="mode === 'build'" #actions>
          <UiButton
            variant="ghost"
            size="sm"
            :aria-label="`Move ${widget.title} earlier`"
            :disabled="index === 0"
            @click="moveWidget(index, -1)"
            >↑</UiButton
          >
          <UiButton
            variant="ghost"
            size="sm"
            :aria-label="`Move ${widget.title} later`"
            :disabled="index === widgets.length - 1"
            @click="moveWidget(index, 1)"
            >↓</UiButton
          >
          <UiButton
            variant="ghost"
            size="sm"
            :aria-label="`Configure ${widget.title}`"
            @click="configure(widget)"
            >Configure</UiButton
          >
          <UiButton
            variant="ghost"
            size="sm"
            :aria-label="`Remove ${widget.title}`"
            @click="removeWidget(widget)"
            >Remove</UiButton
          >
        </template>
        <template v-if="widget.kind === 'metric'">
          <p class="ui-kpi-value">
            {{
              formatMeasure(
                aggregateSales(
                  widgetRecords(widget),
                  widget.measure,
                  widget.aggregation,
                ),
                widget.measure,
              )
            }}
          </p>
          <p class="text-ui-meta text-muted">{{ widget.golRef }}</p>
        </template>
        <MeasureChart
          v-else-if="widget.kind === 'chart'"
          :definition="widget"
          :records="widgetRecords(widget)"
          :selected="selectedKeys(widget)"
          :interactive="widget.linkSelection"
          @select="select"
        />
        <SiteMap
          v-else-if="widget.kind === 'map'"
          :selected="widget.linkSelection ? selection.siteIds : []"
          :interactive="widget.linkSelection"
          @select="select('site', $event)"
        />
        <PivotTable
          v-else
          :records="widgetRecords(widget)"
          :dimension="widget.dimension"
          :aggregation="widget.aggregation"
          :measures="[widget.measure]"
        />
      </UiCard>
    </div>

    <UiInspector v-model:open="library" title="Widget library">
      <div class="grid px-4 pb-4">
        <p class="pb-3 text-ui text-muted">
          Add a visualization using the synthetic data already available in this
          workspace.
        </p>
        <UiButton
          v-for="kind in widgetKinds"
          :key="kind"
          align="start"
          variant="ghost"
          class="w-full border-t border-border"
          @click="addWidget(kind)"
          >{{ widgetNames[kind] }}</UiButton
        >
      </div>
    </UiInspector>
    <WidgetInspector
      v-model:open="inspection"
      :widget="inspected"
      @apply="updateWidget"
    />
  </div>
  <UiEmptyState
    v-else
    title="Dashboard not found"
    description="Choose a dashboard from the demonstration catalog."
  >
    <NuxtLink
      to="/analyze/dashboards"
      class="text-primary-foreground underline"
    >
      All dashboards
    </NuxtLink>
  </UiEmptyState>
</template>

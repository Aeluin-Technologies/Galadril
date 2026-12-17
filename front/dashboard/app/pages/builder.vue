<script setup lang="ts">
import { GridLayout, GridItem } from "grid-layout-plus";
import { useMediaQuery } from "@vueuse/core";
import {
  PlusIcon,
  PencilSquareIcon,
  TrashIcon,
  ChartBarIcon,
  ArrowDownTrayIcon,
} from "@heroicons/vue/24/outline";
import type { WidgetConfig, WidgetLayout } from "~/types/widget-layout";
import { useOnboardingStore } from "~/stores/useOnboarding";
import type { IamPermission } from "~/composables/useIamPermissions";

const { t } = useI18n();
const onboarding = useOnboardingStore();
const compact = useMediaQuery("(width < 42rem)");

const widgetOptions = computed(() => [
  { id: "Inference", label: t("pipeline.partition.title") },
  { id: "Card", label: t("builder.widgets.card") },
  { id: "LineChart", label: t("builder.widgets.line_chart") },
  { id: "Alerts", label: t("builder.widgets.alerts") },
  { id: "Objects", label: t("builder.widgets.objects") },
  { id: "Map", label: t("builder.widgets.map") },
]);

const dashboardName = ref("");
const permissions = ref<IamPermission[]>([]);
const widgetIdCounter = ref(2);

const layout = ref<WidgetLayout[]>([
  {
    x: 0,
    y: 0,
    w: 4,
    h: 4,
    i: "1",
    type: "Card",
    config: {
      title: t("administration.copy.new_indicator"),
      value: "0",
      trend: "Stable",
      icon: markRaw(ChartBarIcon),
    },
  },
]);
const visibleWidgets = computed(() =>
  compact.value
    ? layout.value.toSorted(
        (first, second) => first.y - second.y || first.x - second.x,
      )
    : layout.value,
);

const isConfigModalOpen = ref(false);

const activeWidget = ref<WidgetLayout | undefined>(undefined);

const addWidget = (type: string) => {
  let w = 4;
  let h = 4;
  let config: WidgetConfig = {};

  if (type === "Inference") {
    w = 8;
    h = 14;
  } else if (type === "Map") {
    w = 8;
    h = 12;
  } else if (type === "LineChart") {
    w = 8;
    h = 12;
    config = {
      title: t("administration.copy.new_chart"),
      data: [],
      categories: [],
      icon: markRaw(ChartBarIcon),
    };
  } else if (type === "Alerts") {
    w = 4;
    h = 8;
    config = { title: t("administration.copy.new_alerts"), alerts: [] };
  } else if (type === "Objects") {
    w = 12;
    h = 8;
    config = { title: t("administration.copy.new_objects"), items: [] };
  } else if (type === "Card") {
    config = {
      title: t("administration.copy.new_indicator"),
      value: "0",
      trend: "Stable",
      icon: markRaw(ChartBarIcon),
    };
  }

  const maxY = layout.value.reduce(
    (max, item) => Math.max(max, item.y + item.h),
    0,
  );

  layout.value.push({
    x: 0,
    y: maxY,
    w,
    h,
    i: String(widgetIdCounter.value++),
    type,
    config,
  });
};

const removeWidget = (id: string) => {
  layout.value = layout.value.filter((item) => item.i !== id);
};

const openConfig = (widget: WidgetLayout) => {
  activeWidget.value = widget;
  isConfigModalOpen.value = true;
};

const saveConfig = (updatedWidget: WidgetLayout) => {
  const index = layout.value.findIndex((item) => item.i === updatedWidget.i);
  if (index !== -1) layout.value[index] = updatedWidget;
};

const saveDashboard = () => {
  const exportPayload = {
    name: dashboardName.value || "Untitled Dashboard",
    permissions: permissions.value,
    layout: layout.value.map((item) => {
      const { icon, ...config } = item.config;
      return {
        ...item,
        config: icon ? { ...config, iconRef: "ChartBarIcon" } : config,
      };
    }),
  };

  const dataStr =
    "data:text/json;charset=utf-8," +
    encodeURIComponent(JSON.stringify(exportPayload, null, 2));
  const downloadAnchorNode = document.createElement("a");
  downloadAnchorNode.setAttribute("href", dataStr);
  downloadAnchorNode.setAttribute(
    "download",
    `${exportPayload.name.replace(/\s+/g, "_")}.json`,
  );
  document.body.appendChild(downloadAnchorNode);
  downloadAnchorNode.click();
  downloadAnchorNode.remove();
  onboarding.setStepCompleted("dashboard");
};
</script>

<template>
  <div class="space-y-6 p-4 sm:p-6 lg:p-8">
    <UiPageHeader :title="$t('builder.title')">
      <template #actions>
        <NuxtLink class="cds--btn cds--btn--tertiary" to="/analytics">{{
          t("analytics.title")
        }}</NuxtLink>
        <UiButton variant="secondary" @click="saveDashboard">
          <template #leading><ArrowDownTrayIcon aria-hidden="true" /></template>
          {{ $t("builder.save_dashboard") }}
        </UiButton>
        <UiMenu
          :label="$t('builder.add_widget')"
          :items="widgetOptions"
          @select="addWidget"
        >
          <template #icon><PlusIcon aria-hidden="true" /></template>
        </UiMenu>
      </template>
    </UiPageHeader>

    <div
      class="cds--css-grid cds--css-grid--full-width ui-workspace-grid items-start gap-y-4"
    >
      <aside
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-4 min-w-0 lg:pe-4"
        :aria-label="$t('builder.settings')"
      >
        <div class="space-y-5 bg-layer p-4">
          <h2 class="ui-heading-section">{{ $t("builder.settings") }}</h2>
          <UiInput
            v-model="dashboardName"
            :label="$t('builder.title_placeholder')"
          />
          <UploadPermissionManager
            v-model="permissions"
            :simple-presets="true"
          />
        </div>
      </aside>

      <section
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-12 min-w-0 bg-surface-muted"
      >
        <h2
          id="dashboard-canvas-title"
          class="ui-heading-section border-b border-layer-border bg-layer px-4 py-4"
        >
          {{ $t("builder.canvas") }}
        </h2>
        <div
          role="region"
          aria-labelledby="dashboard-canvas-title"
          tabindex="0"
          class="overflow-x-auto focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
        >
          <GridLayout
            v-model:layout="layout"
            class="builder-layout"
            :col-num="12"
            :row-height="30"
            :is-draggable="!compact"
            :is-resizable="!compact"
            :vertical-compact="true"
            :margin="[16, 16]"
            :use-css-transforms="true"
          >
            <GridItem
              v-for="item in visibleWidgets"
              :key="item.i"
              :x="item.x"
              :y="item.y"
              :w="item.w"
              :h="item.h"
              :i="item.i"
              role="group"
              :aria-label="
                item.config.title ||
                widgetOptions.find(({ id }) => id === item.type)?.label
              "
              :data-widget-type="item.type"
              drag-allow-from=".builder-widget__toolbar"
              class="builder-widget cds--layer-one"
            >
              <div class="builder-widget__toolbar">
                <span
                  v-if="!compact"
                  class="builder-widget__handle"
                  aria-hidden="true"
                />
                <UiIconButton
                  variant="ghost"
                  size="sm"
                  :icon="PencilSquareIcon"
                  :label="$t('ui.actions.edit')"
                  @click="openConfig(item)"
                />
                <UiIconButton
                  variant="danger"
                  size="sm"
                  :icon="TrashIcon"
                  :label="$t('ui.actions.delete')"
                  @click="removeWidget(item.i)"
                />
              </div>

              <div class="builder-widget__preview">
                <WidgetCard v-if="item.type === 'Card'" v-bind="item.config" />
                <template v-else-if="item.type === 'Inference'">
                  <PipelinePartitionExplorer
                    v-if="item.config.pipelineId && item.config.stepId"
                    :pipeline="item.config.pipelineId"
                    :step="item.config.stepId"
                    :run="item.config.runId"
                    dashboard
                  />
                  <p v-else>{{ $t("pipeline.partition.configure") }}</p>
                </template>
                <LazyWidgetMap
                  v-else-if="item.type === 'Map'"
                  :points="[]"
                  preview
                />
                <LazyWidgetLineChart
                  v-else-if="item.type === 'LineChart'"
                  v-bind="item.config"
                  preview
                />
                <WidgetAlerts
                  v-else-if="item.type === 'Alerts'"
                  v-bind="item.config"
                />
                <WidgetObjects
                  v-else-if="item.type === 'Objects'"
                  v-bind="item.config"
                />
              </div>
            </GridItem>
          </GridLayout>
        </div>
      </section>
    </div>

    <WidgetConfigModal
      :is-open="isConfigModalOpen"
      :widget="activeWidget"
      @close="isConfigModalOpen = false"
      @save="saveConfig"
    />
  </div>
</template>

<style scoped>
.builder-layout {
  --vgl-placeholder-bg: var(--ui-focus);
  --vgl-placeholder-opacity: 20%;
  --vgl-resizer-border-color: var(--ui-border-control);
  min-block-size: 24rem;
}

.builder-layout,
.builder-widget {
  transition-duration: var(--ui-duration);
  transition-timing-function: var(--ui-ease-productive);
}

.builder-widget {
  display: flex;
  min-inline-size: 0;
  flex-direction: column;
  border: 1px solid var(--ui-layer-border);
  background: var(--ui-layer);
}

.builder-widget:focus-within {
  border-color: var(--ui-focus);
}

.builder-widget__toolbar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: flex-end;
  border-block-end: 1px solid var(--ui-layer-border);
  cursor: move;
}

.builder-widget__handle {
  inline-size: 1rem;
  block-size: 1rem;
  flex: none;
  margin-inline: var(--ui-space-03) auto;
  background: var(--ui-muted);
  mask: var(--ui-draggable-icon) center / contain no-repeat;
}

.builder-widget__preview {
  min-block-size: 0;
  min-inline-size: 0;
  flex: 1;
  overflow: auto;
}

@media (width < 42rem) {
  .builder-layout {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    block-size: auto !important;
    min-block-size: 0;
    gap: var(--ui-space-05);
    padding: var(--ui-space-05);
  }

  /* Inline geometry belongs to the desktop editor and stays in the export. */
  .builder-widget {
    position: relative !important;
    width: 100% !important;
    height: auto !important;
    transform: none !important;
  }

  .builder-widget__toolbar {
    cursor: auto;
  }

  .builder-widget:is([data-widget-type="Map"], [data-widget-type="LineChart"])
    .builder-widget__preview {
    block-size: 18rem;
    flex: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .builder-layout,
  .builder-widget {
    transition: none;
  }
}
</style>

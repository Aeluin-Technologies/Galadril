<script setup lang="ts">
import { useOnboardingStore } from "~/stores/useOnboarding";
import type { PipelineSummary } from "~/utils/pipeline";

const onboarding = useOnboardingStore();
const catalog = usePipelineCatalog();
const { session } = useAccount();
const searchOpen = useState<boolean>("global-command-bar", () => false);
const pipelines = shallowRef<readonly PipelineSummary[]>([]);
const catalogState = ref<"loading" | "ready" | "unavailable">("loading");
let request = 0;
let active = false;

const refresh = async () => {
  const version = ++request;
  catalog.cancel();
  pipelines.value = [];
  if (!active) return;
  catalogState.value = "loading";
  try {
    const result = await catalog.browse();
    if (version !== request) return;
    pipelines.value = result;
    catalogState.value = "ready";
    if (result.length && !onboarding.hasCreatedPipeline)
      onboarding.setStepCompleted("pipeline");
  } catch {
    if (version === request) catalogState.value = "unavailable";
  }
};

const enter = () => {
  if (active) return;
  active = true;
  onboarding.hydrate();
  void refresh();
};
onMounted(() => {
  enter();
  window.addEventListener("pengolo-access-invalidated", refresh);
});
onActivated(enter);
onDeactivated(() => {
  active = false;
  void refresh();
});
onBeforeUnmount(() => {
  active = false;
  void refresh();
  window.removeEventListener("pengolo-access-invalidated", refresh);
});
watch([() => session.value?.tenant, () => session.value?.subject], refresh);

const steps = computed(() => [
  {
    id: "pipeline",
    complete: onboarding.hasCreatedPipeline,
    href: "/pipeline/new",
  },
  { id: "ingest", complete: onboarding.hasIngestedData, href: undefined },
  { id: "dashboard", complete: onboarding.hasBuiltDashboard, href: "/builder" },
]);
const nextStep = computed(() => steps.value.find((step) => !step.complete));
const docsRoot =
  "https://github.com/Aeluin-Technologies/Galadril/blob/main/docs/src";
const guides = [
  { id: "studio", path: "studio/overview.md" },
  { id: "pipeline", path: "configuration/overview.md" },
  { id: "dashboard", path: "studio/dashboard-builder.md" },
] as const;
</script>

<template>
  <div class="studio-home">
    <div class="studio-home-heading">
      <UiPageHeader
        :title="$t(nextStep ? 'onboarding.header.title' : 'studioHome.title')"
        :description="
          nextStep ? $t('onboarding.header.description') : undefined
        "
      >
        <template v-if="!nextStep" #actions>
          <NuxtLink to="/pipeline/new" class="cds--btn cds--btn--primary">
            {{ $t("studioHome.createPipeline") }}
            <span class="cds--btn__icon studio-home-arrow" aria-hidden="true" />
          </NuxtLink>
        </template>
      </UiPageHeader>
    </div>

    <div class="cds--css-grid cds--css-grid--full-width studio-home-content">
      <section
        v-if="nextStep"
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-16 studio-home-panel"
        aria-labelledby="setup-title"
      >
        <h2 id="setup-title" class="ui-heading-section">
          {{ $t("onboarding.setup") }}
        </h2>
        <ol
          class="cds--progress cds--progress--vertical studio-home-progress"
          role="list"
        >
          <li
            v-for="step in steps"
            :key="step.id"
            class="cds--progress-step"
            :class="`cds--progress-step--${step.complete ? 'complete' : step.id === nextStep.id ? 'current' : 'incomplete'}`"
            :aria-current="step.id === nextStep.id ? 'step' : undefined"
          >
            <span class="cds--progress-line" aria-hidden="true" />
            <span class="studio-home-step-indicator" aria-hidden="true" />
            <div class="cds--progress-text">
              <h3 class="cds--progress-label studio-home-step-label">
                {{ $t(`onboarding.steps.${step.id}.title`) }}
              </h3>
              <span class="cds--progress-optional">
                {{
                  $t(
                    step.complete
                      ? "onboarding.status.completed"
                      : step.id === nextStep.id
                        ? "onboarding.status.current"
                        : "onboarding.status.locked",
                  )
                }}
              </span>
            </div>
          </li>
        </ol>
        <section
          class="cds--layer-two studio-home-next"
          :aria-label="$t('onboarding.next')"
        >
          <p>{{ $t(`onboarding.steps.${nextStep.id}.description`) }}</p>
          <NuxtLink
            v-if="nextStep.href"
            :to="nextStep.href"
            class="cds--btn cds--btn--primary"
          >
            {{ $t(`onboarding.steps.${nextStep.id}.label`) }}
            <span class="cds--btn__icon studio-home-arrow" aria-hidden="true" />
          </NuxtLink>
          <button
            v-else
            type="button"
            class="cds--btn cds--btn--primary"
            @click="searchOpen = true"
          >
            {{ $t(`onboarding.steps.${nextStep.id}.label`) }}
            <span class="cds--btn__icon studio-home-arrow" aria-hidden="true" />
          </button>
        </section>
      </section>

      <section
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-16 studio-home-panel studio-home-pipelines"
        aria-labelledby="workspace-pipelines-title"
      >
        <div class="studio-home-section-heading">
          <h2 id="workspace-pipelines-title" class="ui-heading-section">
            {{ $t("pipeline.library.title") }}
          </h2>
          <NuxtLink to="/pipeline" class="cds--link">{{
            $t("studioHome.allPipelines")
          }}</NuxtLink>
        </div>
        <p
          v-if="catalogState === 'loading'"
          role="status"
          class="studio-home-table-state"
        >
          {{ $t("pipeline.library.loading") }}
        </p>
        <UiAlert
          v-else-if="catalogState === 'unavailable'"
          tone="danger"
          :title="$t('pipeline.library.loadError')"
        >
          <UiButton variant="ghost" :action="refresh">{{
            $t("pipeline.library.retry")
          }}</UiButton>
        </UiAlert>
        <UiEmptyState
          v-else-if="!pipelines.length"
          :title="$t('pipeline.library.empty')"
          :description="$t('studioHome.emptyPipelines')"
        >
          <template #illustration><PipelineEmptyIllustration /></template>
        </UiEmptyState>
        <UiTable v-else>
          <thead>
            <tr>
              <th scope="col">{{ $t("pipeline.header.pipeline_name") }}</th>
              <th scope="col">{{ $t("pipeline.library.status") }}</th>
              <th scope="col" class="studio-home-revision">
                {{ $t("pipeline.library.revision") }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="pipeline in pipelines.slice(0, 5)"
              :key="pipeline.pipeline_id"
            >
              <th scope="row">
                <NuxtLink
                  class="cds--link"
                  :to="`/pipeline/${encodeURIComponent(pipeline.pipeline_id)}`"
                >
                  {{ pipeline.name }}
                </NuxtLink>
              </th>
              <td>
                <UiBadge
                  variant="status"
                  :tone="
                    pipeline.lifecycle === 'deployed'
                      ? 'success'
                      : pipeline.lifecycle === 'approved'
                        ? 'info'
                        : 'neutral'
                  "
                >
                  {{
                    $t(
                      `pipeline.lifecycle.states.${pipeline.lifecycle ?? "draft"}`,
                    )
                  }}
                </UiBadge>
              </td>
              <td class="studio-home-revision">
                <code>{{ pipeline.head_revision_id.slice(0, 12) }}</code>
              </td>
            </tr>
          </tbody>
        </UiTable>
      </section>

      <section
        class="cds--sm:col-span-4 cds--md:col-span-8 cds--lg:col-span-16 studio-home-section"
        aria-labelledby="workspace-docs-title"
      >
        <h2 id="workspace-docs-title" class="ui-heading-section">
          {{ $t("studioHome.documentation") }}
        </h2>
        <div class="studio-home-guides">
          <a
            v-for="guide in guides"
            :key="guide.id"
            :href="`${docsRoot}/${guide.path}`"
            :aria-labelledby="`studio-guide-${guide.id}`"
            class="cds--tile cds--tile--clickable studio-home-guide"
          >
            <div>
              <h3 :id="`studio-guide-${guide.id}`">
                {{ $t(`studioHome.guides.${guide.id}.title`) }}
              </h3>
              <p>{{ $t(`studioHome.guides.${guide.id}.description`) }}</p>
            </div>
            <span class="studio-home-external" aria-hidden="true" />
          </a>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.studio-home {
  min-block-size: 100%;
  background: var(--ui-canvas);
}

.studio-home-heading {
  padding: var(--ui-space-07) var(--ui-space-06);
  background: var(--ui-layer);
  border-block-end: 1px solid var(--ui-layer-border);
}

.studio-home-content {
  gap: var(--ui-space-05) 0;
  padding-block: var(--ui-space-06);
}

.studio-home-panel,
.studio-home-section {
  min-inline-size: 0;
  margin-inline: var(--cds-grid-gutter-start) var(--cds-grid-gutter-end);
}

.studio-home-panel {
  display: grid;
  align-content: start;
  gap: var(--ui-space-05);
  padding: var(--ui-space-06);
  background: var(--ui-layer);
}

.studio-home-panel p {
  color: var(--ui-muted);
}

.studio-home-next {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--ui-space-05);
  padding: var(--ui-space-05);
  background: var(--ui-layer);
}

.studio-home-next p {
  flex: 1 1 18rem;
}

.studio-home-pipelines {
  gap: 0;
  padding: 0;
}

.studio-home-pipelines .studio-home-section-heading,
.studio-home-table-state {
  padding: var(--ui-space-05) var(--ui-space-06);
}

.studio-home-pipelines .cds--data-table th,
.studio-home-pipelines .cds--data-table td {
  overflow-wrap: anywhere;
}

.studio-home-pipelines code {
  font: 0.75rem / 1.5 var(--ui-font-mono);
  color: var(--cds-text-secondary);
}

.studio-home-guides {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
  gap: var(--ui-space-05);
  margin-block-start: var(--ui-space-05);
}

.studio-home-guide {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: var(--ui-space-03);
  min-block-size: calc(var(--ui-space-10) + var(--ui-space-06));
}

.studio-home-guide h3 {
  font-weight: 600;
}

.studio-home-guide p {
  margin-block-start: var(--ui-space-03);
  color: var(--ui-muted);
}

.studio-home-arrow,
.studio-home-external {
  flex: none;
  inline-size: 1rem;
  block-size: 1rem;
  background: currentColor;
  mask: var(--ui-arrow-right) center / contain no-repeat;
}

.studio-home-external {
  mask-image: var(--ui-launch-icon);
}

.studio-home-section-heading {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--ui-space-03);
  inline-size: 100%;
}

.studio-home-progress .studio-home-step-label {
  max-inline-size: none;
  box-shadow: none;
}

@media (width >= 42rem) {
  .studio-home-progress {
    flex-direction: row;
  }

  .studio-home-progress .cds--progress-step {
    flex: 1;
    gap: var(--ui-space-03);
    padding-block: var(--ui-space-03);
    padding-inline-end: var(--ui-space-03);
    min-block-size: 0;
  }

  .studio-home-progress .cds--progress-line {
    inline-size: 100%;
    block-size: 2px;
  }
}

@media (width < 42rem) {
  .studio-home-heading,
  .studio-home-panel:not(.studio-home-pipelines) {
    padding: var(--ui-space-05);
  }

  .studio-home-content {
    padding-block: var(--ui-space-05);
  }

  .studio-home-progress .cds--progress-step {
    min-block-size: var(--ui-shell-height);
  }

  .studio-home-pipelines .studio-home-revision {
    display: none;
  }
}

.studio-home-step-indicator {
  flex: none;
  inline-size: 1rem;
  block-size: 1rem;
  margin-inline: var(--ui-space-03);
  border: 1px solid var(--cds-icon-secondary);
  border-radius: 50%;
}

.cds--progress-step--current .studio-home-step-indicator {
  border: 4px solid var(--cds-interactive);
}

.cds--progress-step--complete .studio-home-step-indicator {
  border: 0;
  border-radius: 0;
  background: var(--cds-interactive);
  mask: var(--ui-checkmark-filled) center / contain no-repeat;
}
</style>

<script setup lang="ts">
import GolSourceEditor from "../../../../app/components/Ontology/GolSourceEditor.vue";
import type { GolSourceFile } from "../../../../app/types/ontology";
import { reviewChanges } from "../../../../app/utils/pipeline-review";
import RegistryPipelineEditor from "./RegistryPipelineEditor.vue";
import RegistrySourceDiff from "./RegistrySourceDiff.vue";
import {
  baseGol,
  basePipeline,
  changedGol,
  changedPipeline,
  dashboardSources,
  registryResources,
  reviewLabels,
  transitionReview,
} from "./registry";
import type { RegistryChange, ReviewAction, ReviewState } from "./registry";

const props = defineProps<{ change: RegistryChange }>();
const state = defineModel<ReviewState>("state", { required: true });
const modes = ["Text", "Structure", "Semantics", "Edit draft"] as const;
const mode = ref<(typeof modes)[number]>("Text");
const resourceId = ref(props.change.resources[0] ?? "");
const resource = computed(() =>
  registryResources.find(({ id }) => id === resourceId.value),
);
const original = computed(() =>
  resource.value?.kind === "Pipeline"
    ? { path: "pipeline.json", text: JSON.stringify(basePipeline, null, 2) }
    : resource.value?.kind === "Dashboard"
      ? { path: "sales-overview.json", text: dashboardSources.before }
      : baseGol,
);
const candidate = computed(() =>
  resource.value?.kind === "Pipeline"
    ? {
        path: original.value.path,
        text: JSON.stringify(changedPipeline, null, 2),
      }
    : resource.value?.kind === "Dashboard"
      ? { path: original.value.path, text: dashboardSources.after }
      : changedGol,
);
const drafts = reactive(new Map<string, string>());
const activeDraft = computed({
  get: () => drafts.get(resourceId.value) ?? candidate.value.text,
  set: (text: string) => {
    drafts.set(resourceId.value, text);
  },
});
const before = computed<GolSourceFile[]>(() => [original.value]);
const after = computed<GolSourceFile[]>(() => [
  { path: candidate.value.path, text: activeDraft.value },
]);
const message = ref("");
const resolution = ref<"proposed" | "base">("proposed");
const hasCustomDrafts = computed(() =>
  props.change.resources.some((id) => {
    const text = drafts.get(id);
    return (
      text !== undefined && text !== changedGol.text && text !== baseGol.text
    );
  }),
);
const keepsLegacySource = computed(() => drafts.get("sales") === baseGol.text);
const structure = computed(() => {
  if (resource.value?.kind === "Pipeline")
    return reviewChanges(basePipeline, changedPipeline).map(
      ({ label, kind }) => ({
        name: label,
        kind: { added: "Added", removed: "Removed", modified: "Modified" }[
          kind
        ],
      }),
    );
  if (resource.value?.kind === "Dashboard")
    return [{ name: "Revenue widget title", kind: "Modified" }];
  if (keepsLegacySource.value) return [];
  return [
    { name: "Sale.legacySource", kind: "Removed" },
    { name: "Sale.sourceReference", kind: "Added" },
  ];
});
const semantic = computed(() =>
  resource.value?.kind === "Ontology"
    ? keepsLegacySource.value
      ? "The selected resolution retains the legacy source field for downstream consumers."
      : "Consumers receive an explicit source reference. The old field is removed and has no alias in this revision."
    : resource.value?.kind === "Pipeline"
      ? "Rejected orders remain available for review. Accepted orders continue to flow to the same warehouse."
      : "This revision changes a label. The measure, grouping and access rules are unchanged.",
);

const updateState = (action: ReviewAction) => {
  const next = transitionReview(state.value, action);
  if (next === state.value) return;
  state.value = next;
  message.value = `${reviewLabels[next]} in this demo session.`;
};

const resolveConflict = () => {
  drafts.set(
    "sales",
    resolution.value === "base" ? baseGol.text : changedGol.text,
  );
  state.value = "draft";
  message.value = "The demo conflict resolution was recorded in this session.";
};
</script>

<template>
  <div class="space-y-5">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div>
        <p class="font-mono text-ui-meta text-muted">
          {{ change.from }} → {{ change.to }}
        </p>
        <h2 class="ui-heading-section mt-1">{{ change.name }}</h2>
        <p class="mt-2 text-ui text-muted">{{ change.description }}</p>
      </div>
      <UiBadge
        variant="status"
        :tone="
          state === 'conflict'
            ? 'danger'
            : state === 'pending'
              ? 'info'
              : state === 'deployed'
                ? 'success'
                : 'neutral'
        "
      >
        {{ reviewLabels[state] }}
      </UiBadge>
    </div>

    <UiCard v-if="state === 'conflict'" title="Resolve conflict">
      <p class="mb-4 text-ui">
        Both revisions changed the source field on <code>Sale</code>. Choose
        which version the draft will keep.
      </p>
      <UiSelect
        v-model="resolution"
        label="Sale source field"
        :options="[
          {
            value: 'proposed',
            label: 'Keep sourceReference from the proposed revision',
          },
          { value: 'base', label: 'Keep legacySource from the base revision' },
        ]"
      />
      <template #footer>
        <UiButton variant="secondary" @click="resolveConflict"
          >Record resolution</UiButton
        >
      </template>
    </UiCard>

    <div
      class="grid min-w-0 gap-px bg-layer-border lg:grid-cols-[12rem_minmax(0,1fr)]"
    >
      <nav class="bg-layer p-2" aria-label="Resources in this change">
        <p class="px-2 py-2 text-ui-meta text-muted">
          Resources in this change
        </p>
        <UiButton
          v-for="id in change.resources"
          :key="id"
          variant="ghost"
          size="sm"
          align="start"
          :aria-pressed="resourceId === id"
          class="w-full"
          @click="resourceId = id"
        >
          {{ registryResources.find((item) => item.id === id)?.name ?? id }}
        </UiButton>
      </nav>
      <div class="min-w-0 bg-layer">
        <nav
          class="flex flex-wrap border-b border-layer-border"
          aria-label="Comparison views"
        >
          <UiButton
            v-for="item in modes"
            :key="item"
            variant="ghost"
            :aria-pressed="mode === item"
            @click="mode = item"
            >{{ item }}</UiButton
          >
        </nav>

        <RegistrySourceDiff
          v-if="mode === 'Text'"
          :before="before"
          :after="after"
        />
        <div v-else-if="mode === 'Structure'" class="overflow-x-auto">
          <UiTable>
            <caption class="sr-only">
              Structural changes in the prepared revision
            </caption>
            <thead>
              <tr>
                <th scope="col">Element</th>
                <th scope="col">Change</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!structure.length">
                <td colspan="2">This resolution retains the base structure.</td>
              </tr>
              <tr v-for="item in structure" :key="item.name">
                <th scope="row">{{ item.name }}</th>
                <td>{{ item.kind }}</td>
              </tr>
            </tbody>
          </UiTable>
          <p v-if="hasCustomDrafts" class="p-4 text-ui text-muted">
            This comparison describes the prepared revision. The source view
            shows local edits.
          </p>
        </div>
        <div v-else-if="mode === 'Semantics'" class="space-y-3 p-4">
          <h3 class="text-ui font-semibold">Prepared semantic assessment</h3>
          <p class="text-ui">{{ semantic }}</p>
          <p class="text-ui text-muted">
            This assessment describes the prepared revision in the demo data.
          </p>
        </div>
        <div v-else class="space-y-4 p-4">
          <RegistryPipelineEditor
            v-if="resource?.kind === 'Pipeline'"
            :key="resourceId"
            :definition="changedPipeline"
          />
          <GolSourceEditor
            v-else-if="resource?.kind === 'Ontology'"
            v-model="activeDraft"
            label="GOL source"
            :disabled="state === 'deployed' || state === 'published'"
          />
          <pre v-else class="overflow-auto bg-canvas p-4 text-ui-meta">{{
            candidate.text
          }}</pre>
        </div>
      </div>
    </div>

    <div
      class="flex flex-wrap items-center gap-3 border-t border-layer-border pt-4"
    >
      <UiButton v-if="state === 'pending'" @click="updateState('approve')"
        >Approve demo review</UiButton
      >
      <UiButton
        v-if="state === 'draft' || state === 'accepted'"
        :disabled="hasCustomDrafts"
        @click="updateState('validate')"
        >Validate demo revision</UiButton
      >
      <UiButton
        v-if="state === 'validated'"
        :disabled="hasCustomDrafts"
        @click="updateState('publish')"
        >Publish demo revision</UiButton
      >
      <UiButton v-if="state === 'published'" @click="updateState('deploy')"
        >Deploy demo revision</UiButton
      >
      <p v-if="hasCustomDrafts" class="text-ui text-muted">
        Validation is available for prepared demo revisions. Restore the
        original source to continue.
      </p>
      <p v-if="message" role="status" class="text-ui">{{ message }}</p>
    </div>
  </div>
</template>

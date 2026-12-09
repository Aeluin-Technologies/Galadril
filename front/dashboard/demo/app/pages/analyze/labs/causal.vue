<script setup lang="ts">
import LabNavigation from "~/components/labs/LabNavigation.vue";
import RelationshipGraph from "~/components/labs/RelationshipGraph.vue";
import {
  causalRelations,
  type CausalRelationId,
} from "~/components/labs/fixtures";

const selected = ref<CausalRelationId>("dispatch");
const relation = computed(() =>
  causalRelations.find(({ id }) => id === selected.value),
);
</script>

<template>
  <div class="space-y-6">
    <UiPageHeader
      eyebrow="Analyze"
      title="Causal Lab"
      description="Inspect candidate drivers of late shipments and the evidence behind each relationship."
    />
    <LabNavigation />
    <div
      class="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,3fr)_minmax(18rem,2fr)]"
    >
      <UiCard
        title="Shipment drivers"
        description="Synthetic logistics case study"
      >
        <RelationshipGraph :selected="selected" @select="selected = $event" />
        <p class="mt-4 text-ui-meta text-muted">
          Solid lines represent hypotheses with an illustrative effect estimate.
          Dashed lines show observed associations.
        </p>
      </UiCard>
      <UiCard
        v-if="relation"
        title="Relationship inspector"
        :description="`${relation.from} → ${relation.to}`"
      >
        <div class="grid gap-4">
          <div>
            <UiBadge
              variant="status"
              :tone="relation.kind === 'Causal hypothesis' ? 'info' : 'neutral'"
            >
              {{ relation.kind }}
            </UiBadge>
          </div>
          <dl class="grid gap-4">
            <div>
              <dt class="text-ui-meta text-muted">Time lag</dt>
              <dd class="text-ui">{{ relation.lag }}</dd>
            </div>
            <div>
              <dt class="text-ui-meta text-muted">Illustrative estimate</dt>
              <dd class="text-ui-title tabular-nums">
                {{ relation.estimate }}
              </dd>
              <dd class="text-ui">{{ relation.interval }}</dd>
            </div>
            <div>
              <dt class="text-ui-meta text-muted">Assumption</dt>
              <dd class="text-ui">{{ relation.assumption }}</dd>
            </div>
            <div>
              <dt class="text-ui-meta text-muted">Evidence fixture</dt>
              <dd class="text-ui">{{ relation.evidence }}</dd>
            </div>
          </dl>
          <NuxtLink
            to="/explore/sources"
            class="text-ui text-primary-foreground underline"
            >Explore source provenance</NuxtLink
          >
        </div>
      </UiCard>
    </div>
  </div>
</template>

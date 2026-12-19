<script setup lang="ts">
import type { PartitionReport } from "~/utils/partition";

type Discovery = NonNullable<PartitionReport["discovery"]>;
defineProps<{ discovery: Discovery; finding: Discovery["findings"][number] }>();
const { t } = useI18n();
</script>
<template>
  <div>
    <h4 class="ui-heading-section">
      {{ t("pipeline.discovery.scope") }}
    </h4>
    <p>
      {{ discovery.series }} ·
      {{ finding.scope.join(" › ") || t("pipeline.partition.root") }}
    </p>
    <p class="text-sm text-muted">
      {{
        t("pipeline.discovery.population", {
          depth: finding.point.depth,
          count: finding.point.size,
        })
      }}
    </p>
  </div>
  <div>
    <h4 class="ui-heading-section">
      {{ t("pipeline.discovery.evidence") }}
    </h4>
    <dl
      class="grid grid-cols-2 gap-3 border-y border-layer-border py-3 tabular-nums sm:grid-cols-3"
    >
      <div>
        <dt class="text-sm text-muted">
          {{ t("pipeline.discovery.measure") }}
        </dt>
        <dd>{{ finding.value }}</dd>
      </div>
      <div>
        <dt class="text-sm text-muted">
          {{ t("pipeline.discovery.threshold") }}
        </dt>
        <dd>{{ finding.threshold }}</dd>
      </div>
      <div v-if="finding.probability !== null">
        <dt class="text-sm text-muted">
          {{ t("pipeline.discovery.probability") }}
        </dt>
        <dd>{{ finding.probability }}</dd>
      </div>
      <template v-if="finding.p !== null">
        <div>
          <dt class="text-sm text-muted">
            {{ t("pipeline.discovery.rawP") }}
          </dt>
          <dd>{{ finding.p }}</dd>
        </div>
        <div>
          <dt class="text-sm text-muted">
            {{ t("pipeline.discovery.adjusted") }}
          </dt>
          <dd>{{ finding.adjusted }}</dd>
        </div>
        <div>
          <dt class="text-sm text-muted">
            {{ t("pipeline.discovery.alpha") }}
          </dt>
          <dd>{{ discovery.alpha }}</dd>
        </div>
      </template>
      <div v-for="item in finding.evidence" :key="item.name">
        <dt class="text-sm text-muted">{{ item.name }}</dt>
        <dd>{{ item.value }}</dd>
      </div>
    </dl>
  </div>
  <div>
    <h4 class="ui-heading-section">{{ discovery.method }}</h4>
    <p>{{ discovery.evaluation }}</p>
    <p class="mt-2 text-sm text-muted">
      {{ t("pipeline.discovery.assumptions") }}
    </p>
    <p>{{ discovery.assumptions }}</p>
    <template v-if="discovery.roles.length">
      <p class="mt-2 text-sm text-muted">
        {{ t("pipeline.partition.features") }}
      </p>
      <p v-for="role in discovery.roles" :key="role.name">
        {{ role.name }} · {{ role.field }}
      </p>
    </template>
    <template v-if="discovery.parameters.length">
      <p class="mt-2 text-sm text-muted">
        {{ t("pipeline.discovery.parameters") }}
      </p>
      <p v-for="parameter in discovery.parameters" :key="parameter.name">
        {{ parameter.name }} · {{ JSON.stringify(parameter.value) }}
      </p>
    </template>
  </div>
  <section>
    <h4 class="ui-heading-section">
      {{ t("pipeline.discovery.axes") }}
    </h4>
    <p v-for="(axis, index) in discovery.axes" :key="index">
      {{ index + 1 }} · {{ t("pipeline.partition." + axis.kind) }} ·
      {{ [axis.field, axis.longitude].filter(Boolean).join(", ") }}
      <span v-for="param in axis.sizes" :key="param.key">
        · {{ t("pipeline.partition." + param.key) }} {{ param.value }}</span
      >
    </p>
    <p class="text-sm text-muted">
      {{
        t("pipeline.discovery.family", {
          n: discovery.findings.length,
          total: discovery.family,
        })
      }}
    </p>
    <UiAlert v-if="discovery.truncated" tone="warning">{{
      t("pipeline.discovery.truncated")
    }}</UiAlert>
  </section>
</template>

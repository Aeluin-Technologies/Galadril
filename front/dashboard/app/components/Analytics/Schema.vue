<script setup lang="ts">
import type { Definition, Measure, Relation } from "~/utils/analytics/index";
import { evidenceRole } from "~/utils/analytics/definition";
import { identifier } from "~/utils/boards/authoring";
const draft = defineModel<Definition>({ required: true });
const { t } = useI18n();
const fields = computed(() =>
  draft.value.fields.map((item) => ({
    value: item.id,
    label: item.label || item.id,
  })),
);
const ops: Measure["op"][] = [
  "sum",
  "mean",
  "count",
  "distinct",
  "ratio",
  "min",
  "max",
  "median",
];
const roles: NonNullable<Measure["role"]>[] = [
  "observed",
  "forecast",
  "lower",
  "upper",
  "discovery",
  "causal",
  "simulated",
  "evaluated",
];
const requiredRole = (id: string) =>
  evidenceRole(
    draft.value.sources.find((source) => source.id === id)?.input.fields ?? [],
  );
const cards: Relation["cardinality"][] = [
  "manyToOne",
  "oneToOne",
  "manyToMany",
];
const addMeasure = () => {
  const field = draft.value.fields[0];
  if (field)
    draft.value.measures.push({
      id: identifier("measure"),
      field: field.id,
      source: field.source,
      label: "",
      op: "count",
    });
};
const assign = (item: Measure, id: string | undefined) => {
  const field = draft.value.fields.find((f) => f.id === id);
  if (field) {
    item.field = field.id;
    item.source = field.source;
    const role = requiredRole(field.source);
    if (role) item.role = role;
    else if (item.role === "simulated" || item.role === "evaluated")
      delete item.role;
    delete item.unit;
  }
};
const change = (item: Measure, op: Measure["op"] | undefined) => {
  if (!op) return;
  item.op = op;
  delete item.unit;
  if (op !== "ratio") delete item.denominator;
};
const addRelation = () => {
  const from = draft.value.fields[0];
  const to = draft.value.fields.find((item) => item.source !== from?.source);
  if (from && to)
    (draft.value.relations ??= []).push({
      id: identifier("link"),
      from: from.id,
      to: to.id,
      cardinality: "manyToOne",
    });
};
const changeLevels = (item: Measure, keys: string[] | undefined) => {
  item.nonAdditive = keys ?? [];
};
</script>
<template>
  <div class="grid min-w-0 gap-4">
    <h3 class="ui-heading-section">{{ t("analytics.measures") }}</h3>
    <section
      v-for="(item, index) in draft.measures"
      :key="item.id"
      class="grid min-w-0 gap-3 border-t border-layer-border pt-3 md:grid-cols-3"
    >
      <UiInput v-model="item.label" required :label="t('analytics.label')" />
      <UiSelect
        :model-value="item.field"
        :options="fields"
        :label="t('analytics.property')"
        @update:model-value="assign(item, $event)"
      />
      <UiSelect
        :model-value="item.op"
        :label="t('analytics.op')"
        :options="
          ops.map((value) => ({ value, label: t('analytics.' + value) }))
        "
        @update:model-value="change(item, $event)"
      />
      <UiSelect
        v-if="item.op === 'ratio'"
        v-model="item.denominator"
        :options="fields"
        :label="t('analytics.denominator')"
      />
      <UiSelect
        v-model="item.role"
        :options="
          roles
            .filter((role) =>
              requiredRole(item.source)
                ? role === requiredRole(item.source)
                : role !== 'simulated' && role !== 'evaluated',
            )
            .map((value) => ({
              value,
              label: t('analytics.visual.' + value),
            }))
        "
        :placeholder="
          t('analytics.visual.' + (requiredRole(item.source) ?? 'observed'))
        "
        :label="t('analytics.role')"
      />
      <AnalyticsAxisPicker
        :model-value="item.nonAdditive ?? []"
        :label="t('analytics.required')"
        :items="draft.fields"
        @update:model-value="changeLevels(item, $event)"
      />
      <UiButton
        variant="ghost"
        :disabled="draft.measures.length === 1"
        @click="draft.measures.splice(index, 1)"
        >{{ t("analytics.remove", { label: item.label }) }}</UiButton
      >
    </section>
    <UiButton
      variant="secondary"
      :disabled="draft.measures.length >= 32"
      @click="addMeasure"
      >{{ t("analytics.addMeasure") }}</UiButton
    >
    <h3 class="ui-heading-section">{{ t("analytics.hierarchies") }}</h3>
    <section
      v-for="(item, index) in draft.hierarchies"
      :key="item.id"
      class="grid gap-3 md:grid-cols-3"
    >
      <UiInput v-model="item.label" required :label="t('analytics.label')" />
      <AnalyticsAxisPicker
        v-model="item.levels"
        :label="t('analytics.levels')"
        :items="draft.fields"
      />
      <UiButton variant="ghost" @click="draft.hierarchies?.splice(index, 1)">{{
        t("analytics.remove", { label: item.label })
      }}</UiButton>
    </section>
    <UiButton
      variant="secondary"
      :disabled="(draft.hierarchies?.length ?? 0) >= 12"
      @click="
        (draft.hierarchies ??= []).push({
          id: identifier('levels'),
          label: '',
          levels: [],
        })
      "
      >{{ t("analytics.addHierarchy") }}</UiButton
    >
    <h3 class="ui-heading-section">{{ t("analytics.relations") }}</h3>
    <section
      v-for="(item, index) in draft.relations"
      :key="item.id"
      class="grid gap-3 md:grid-cols-4"
    >
      <UiSelect
        v-model="item.from"
        :options="fields"
        :label="t('analytics.left')"
      />
      <UiSelect
        v-model="item.to"
        :options="fields"
        :label="t('analytics.right')"
      />
      <UiSelect
        v-model="item.cardinality"
        :label="t('analytics.cardinality')"
        :options="
          cards.map((value) => ({ value, label: t('analytics.' + value) }))
        "
      />
      <UiButton variant="ghost" @click="draft.relations?.splice(index, 1)">{{
        t("analytics.remove", { label: t("analytics.relation") })
      }}</UiButton>
    </section>
    <UiButton
      variant="secondary"
      :disabled="
        draft.sources.length < 2 || (draft.relations?.length ?? 0) >= 12
      "
      @click="addRelation"
      >{{ t("analytics.addRelation") }}</UiButton
    >
  </div>
</template>

<script setup lang="ts">
import { compareRuns, type Study } from "~/utils/analytics/study";

const props = defineProps<{
  study: Study;
  language: "en" | "fr";
  expert: boolean;
}>();
const { locale, t } = useI18n();
const first = props.study.runs[0]?.id ?? "";
const second = props.study.runs[1]?.id ?? first;
const left = ref(first);
const right = ref(second);
const factor = ref<number | string>(1);
const options = computed(() =>
  props.study.runs.map((run) => ({
    label: run.name[props.language],
    value: run.id,
  })),
);
const comparison = computed(() =>
  compareRuns(props.study, left.value, right.value, factor.value),
);
const points = computed(
  () =>
    comparison.value?.rows.flatMap((row) => [
      {
        group: t("extensionStudy.reference"),
        category: row.period,
        value: row.baseline,
      },
      {
        group: t("extensionStudy.alternative"),
        category: row.period,
        value: row.alternative,
      },
    ]) ?? [],
);
const format = computed(
  () =>
    new Intl.NumberFormat(locale.value, {
      maximumSignificantDigits: props.expert ? 10 : 4,
    }),
);
const display = (value: number) => format.value.format(value === 0 ? 0 : value);
const details = computed(() => {
  const leftIndex = props.study.runs.findIndex((run) => run.id === left.value);
  const rightIndex = props.study.runs.findIndex(
    (run) => run.id === right.value,
  );
  return props.study.details.map((detail) => ({
    name: detail.name[props.language],
    a: detail.values[leftIndex]?.[props.language],
    b: detail.values[rightIndex]?.[props.language],
  }));
});
const reset = () => {
  left.value = first;
  right.value = second;
  factor.value = 1;
};
</script>
<template>
  <section class="min-w-0 space-y-4 [overflow-wrap:anywhere]">
    <header class="space-y-2">
      <h3 class="ui-heading-section">
        <bdi>{{ study.title[language] }}</bdi>
      </h3>
      <p class="max-w-prose text-base">
        <bdi>{{ study.context[language] }}</bdi>
      </p>
      <p class="text-ui text-muted">
        <bdi>{{ study.periods[0] }}</bdi
        ><template v-if="study.periods.length > 1">
          – <bdi>{{ study.periods.at(-1) }}</bdi></template
        >
        · <bdi>{{ study.unit[language] }}</bdi>
      </p>
    </header>
    <dl class="grid gap-4 border-y border-layer-border py-4 md:grid-cols-2">
      <div>
        <dt class="font-semibold">{{ t("extensionStudy.assumptions") }}</dt>
        <dd>
          <bdi>{{ study.assumptions[language] }}</bdi>
        </dd>
      </div>
      <div>
        <dt class="font-semibold">{{ t("extensionStudy.uncertainty") }}</dt>
        <dd>
          <bdi>{{ study.uncertainty[language] }}</bdi>
        </dd>
      </div>
    </dl>
    <div class="grid gap-4 md:grid-cols-2">
      <UiSelect
        v-model="left"
        :options="options"
        :label="t('extensionStudy.reference')"
      />
      <UiSelect
        v-model="right"
        :options="options"
        :label="t('extensionStudy.alternative')"
      />
      <UiInput
        v-if="study.linear"
        v-model="factor"
        type="number"
        step="any"
        min="-2"
        max="2"
        :label="t('extensionStudy.factor')"
        :help="t('extensionStudy.scaleHelp')"
        :error="comparison ? undefined : t('extensionStudy.invalid')"
      />
      <UiButton
        v-if="study.linear || left !== first || right !== second"
        class="justify-self-start"
        variant="ghost"
        @click="reset"
        >{{ t("extensionStudy.reset") }}</UiButton
      >
    </div>
    <template v-if="comparison">
      <div role="status" class="grid gap-4 md:grid-cols-2">
        <p>
          <strong
            >A · <bdi>{{ comparison.a.name[language] }}</bdi></strong
          ><br /><bdi>{{ comparison.a.note[language] }}</bdi>
        </p>
        <p>
          <strong
            >B · <bdi>{{ comparison.b.name[language] }}</bdi
            ><template v-if="study.linear && typeof factor === 'number'">
              × {{ display(factor) }}</template
            ></strong
          ><br /><bdi>{{ comparison.b.note[language] }}</bdi>
        </p>
      </div>
      <p class="text-ui-meta text-muted md:hidden">
        {{ t("extensionStudy.scroll") }}
      </p>
      <div
        v-if="expert"
        tabindex="0"
        role="region"
        :aria-label="t('extensionStudy.specification')"
        class="studio-extension-table"
      >
        <UiTable class="min-w-[40rem]">
          <caption class="text-left">
            {{
              t("extensionStudy.specification")
            }}
          </caption>
          <thead>
            <tr>
              <th scope="col">{{ t("extensionStudy.field") }}</th>
              <th scope="col">{{ t("extensionStudy.reference") }}</th>
              <th scope="col">{{ t("extensionStudy.alternative") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th scope="row">{{ t("extensionStudy.identity") }}</th>
              <td class="font-mono">
                <bdi>{{ study.id }} / {{ comparison.a.id }}</bdi>
              </td>
              <td class="font-mono">
                <bdi>{{ study.id }} / {{ comparison.b.id }}</bdi>
              </td>
            </tr>
            <tr v-for="(row, index) in details" :key="index">
              <th scope="row">
                <bdi>{{ row.name }}</bdi>
              </th>
              <td>
                <bdi>{{ row.a }}</bdi>
              </td>
              <td>
                <span v-if="row.a !== row.b" class="font-semibold"
                  >{{ t("extensionStudy.changed") }} · </span
                ><bdi>{{ row.b }}</bdi>
              </td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <LazyScenarioChart
        v-if="comparison.rows.length > 1"
        :title="study.title[language]"
        :axis="t('extensionStudy.period')"
        :unit="study.unit[language]"
        kind="line"
        :points="points"
      />
      <div
        tabindex="0"
        role="region"
        :aria-label="t('extensionStudy.results')"
        class="studio-extension-table"
      >
        <UiTable class="min-w-[32rem] tabular-nums">
          <caption class="text-left">
            <bdi>{{ study.unit[language] }}</bdi>
          </caption>
          <thead>
            <tr>
              <th scope="col">{{ t("extensionStudy.period") }}</th>
              <th scope="col">{{ t("extensionStudy.reference") }}</th>
              <th scope="col">{{ t("extensionStudy.alternative") }}</th>
              <th scope="col">{{ t("extensionStudy.difference") }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in comparison.rows" :key="row.period">
              <th scope="row">{{ row.period }}</th>
              <td>{{ display(row.baseline) }}</td>
              <td>{{ display(row.alternative) }}</td>
              <td>{{ display(row.difference) }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </template>
    <p class="text-ui-meta text-muted">
      {{ t("extensionStudy.source") }} · <bdi>{{ study.source[language] }}</bdi>
    </p>
  </section>
</template>

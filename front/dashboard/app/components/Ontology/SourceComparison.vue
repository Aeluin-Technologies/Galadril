<script setup lang="ts">
import type { GolSourceFile } from "~/types/ontology";
import { compareSources } from "~/utils/ontology-source-comparison";

const props = defineProps<{
  latest: readonly GolSourceFile[];
  draft: readonly GolSourceFile[];
}>();
const open = defineModel<boolean>("open", { required: true });
const emit = defineEmits<{ keep: [] }>();
const files = computed(() =>
  open.value ? compareSources(props.latest, props.draft) : [],
);
const scrollToEdge = (event: KeyboardEvent) => {
  const pane = event.currentTarget;
  if (pane instanceof HTMLElement)
    pane.scrollTo({
      top: event.key === "Home" ? 0 : pane.scrollHeight,
      behavior: "instant",
    });
};
</script>

<template>
  <UiDialog
    v-model:open="open"
    :title="$t('gol.reviewLatest')"
    :description="$t('gol.reviewLatestHelp')"
    presentation="tearsheet"
  >
    <div class="source-comparison">
      <section
        v-for="pane in [
          { key: 'latest', title: $t('gol.latestSource') },
          { key: 'draft', title: $t('gol.localSource') },
        ] as const"
        :key="pane.key"
        :aria-label="pane.title"
        tabindex="0"
        class="source-comparison__pane"
        @keydown.home.self.prevent="scrollToEdge"
        @keydown.end.self.prevent="scrollToEdge"
      >
        <h3>{{ pane.title }}</h3>
        <article v-for="file in files" :key="file.path">
          <h4>{{ file.path }}</h4>
          <p v-if="!file[pane.key]" class="source-comparison__note">
            {{ $t("gol.comparison.missingFile") }}
          </p>
          <ol
            v-else-if="file.lines"
            role="list"
            class="source-comparison__lines"
          >
            <li
              v-for="line in file.lines[pane.key]"
              :key="line.number"
              :data-change="line.change"
              class="source-comparison__line"
            >
              <span class="sr-only">
                {{ $t(`gol.comparison.${line.change}`, { line: line.number }) }}
              </span>
              <span class="source-comparison__number" aria-hidden="true">
                {{ line.number }}
              </span>
              <span class="source-comparison__marker" aria-hidden="true">
                {{
                  line.change === "added"
                    ? "+"
                    : line.change === "removed"
                      ? "−"
                      : ""
                }}
              </span>
              <code>{{ line.text }}</code>
              <span
                v-if="!line.hasNewline && line.change !== 'unchanged'"
                class="source-comparison__note source-comparison__end"
              >
                {{ $t("gol.comparison.noFinalNewline") }}
              </span>
            </li>
          </ol>
          <template v-else>
            <p class="source-comparison__note">
              {{ $t("gol.comparison.highlightUnavailable") }}
            </p>
            <pre>{{ file[pane.key]?.text }}</pre>
          </template>
        </article>
      </section>
    </div>
    <template #footer>
      <button
        class="cds--btn cds--btn--secondary"
        type="button"
        @click="open = false"
      >
        {{ $t("gol.cancel") }}
      </button>
      <button
        class="cds--btn cds--btn--primary"
        type="button"
        @click="emit('keep')"
      >
        {{ $t("gol.keepDraft") }}
      </button>
    </template>
  </UiDialog>
</template>

<style scoped>
.source-comparison {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  block-size: 100%;
  min-block-size: 12rem;
  gap: 1px;
  background: var(--cds-border-subtle-01);
}

.source-comparison__pane {
  overflow: auto;
  overscroll-behavior: contain;
  background: var(--cds-layer-02);
}

.source-comparison__pane:focus-visible {
  outline: 2px solid var(--cds-focus);
  outline-offset: -2px;
}

.source-comparison h3 {
  position: sticky;
  inset-block-start: 0;
  padding: var(--ui-space-03) var(--ui-space-05);
  border-block-end: 1px solid var(--cds-border-subtle-01);
  background: var(--cds-layer-01);
  font-size: 0.875rem;
  font-weight: 600;
}

.source-comparison article {
  padding: var(--ui-space-05);
}

.source-comparison article + article {
  border-block-start: 1px solid var(--cds-border-subtle-01);
}

.source-comparison h4,
.source-comparison pre {
  font: 0.75rem / 1.5 var(--ui-font-mono);
  overflow-wrap: anywhere;
}

.source-comparison h4 {
  margin-block-end: var(--ui-space-03);
  color: var(--cds-text-secondary);
}

.source-comparison__lines {
  margin: 0;
  padding: 0;
  list-style: none;
  font: 0.75rem / 1.5 var(--ui-font-mono);
}

.source-comparison__line {
  display: grid;
  grid-template-columns: 2rem 1rem minmax(0, 1fr);
  min-block-size: 1.5em;
  padding-inline-end: var(--ui-space-03);
  color: var(--cds-text-primary);
}

.source-comparison__line[data-change="added"] {
  background: var(--ui-success-subtle);
}

.source-comparison__line[data-change="removed"] {
  background: var(--ui-danger-subtle);
}

.source-comparison__number {
  padding-inline-end: var(--ui-space-03);
  color: var(--cds-text-secondary);
  text-align: end;
}

.source-comparison__marker {
  color: var(--cds-text-primary);
  font-weight: 600;
}

.source-comparison__line code {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.source-comparison__note {
  color: var(--cds-text-secondary);
  font-size: 0.75rem;
}

.source-comparison__end {
  grid-column: 3;
}

.source-comparison pre {
  white-space: pre-wrap;
}

@media (width < 42rem) {
  .source-comparison {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: repeat(2, minmax(0, 1fr));
  }
}
</style>

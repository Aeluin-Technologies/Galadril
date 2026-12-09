<script setup lang="ts">
import type { SearchHit } from "~/composables/useCommandPaletteSearch";
import { useCommandBarLogic } from "~/composables/useCommandBar";
import { XMarkIcon, CheckCircleIcon } from "@heroicons/vue/24/outline";

const emit = defineEmits<{ select: [item: SearchHit] }>();

const {
  isCommandOpen,
  inputRef,
  activeIndex,
  searchQuery,
  isLoading,
  hasMore,
  loadMore,
  searchFailed,
  visibleItems,
  localAlertMessage,
  isStagingModalOpen,
  isSuccessModalOpen,
  activeStagingData,
  finalUploadedKey,
  handleKeyDown,
  selectItem,
  handleRemoveHistory,
  onUploadSuccess,
  getHitIcon,
  formatHitPayload,
} = useCommandBarLogic(emit);

const listId = useId();
const filtersId = useId();
const filtersOpen = ref(false);
const optionId = (index: number) => `${listId}-${index}`;
const activeItem = computed(() => visibleItems.value[activeIndex.value]);
const groups = computed(() => {
  const rows = visibleItems.value.map((item, index) => ({
    item,
    index,
    ...formatHitPayload(item),
  }));
  return [
    {
      name: "recent",
      rows: rows.filter(
        ({ item }) => "isHistoryItem" in item && item.isHistoryItem,
      ),
    },
    {
      name: "commands",
      rows: rows.filter(
        ({ item }) => "isStaticAction" in item && item.isStaticAction,
      ),
    },
    {
      name: "results",
      rows: rows.filter(
        ({ item }) => !("isHistoryItem" in item) && !("isStaticAction" in item),
      ),
    },
  ].filter((group) => group.rows.length);
});

const onSearchKeyDown = async (event: KeyboardEvent) => {
  handleKeyDown(event);
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    await nextTick();
    document
      .getElementById(optionId(activeIndex.value))
      ?.scrollIntoView({ block: "nearest" });
  }
};

const removeActiveHistory = () => {
  handleRemoveHistory(activeIndex.value);
  inputRef.value?.focus();
};
</script>

<template>
  <UiDialog
    v-model:open="isCommandOpen"
    :title="$t('command_palette.label')"
    presentation="command"
  >
    <div class="command-palette__header">
      <div class="cds--search cds--layout--size-lg">
        <span
          class="cds--search-magnifier-icon ui-search-icon"
          aria-hidden="true"
        />
        <input
          ref="inputRef"
          v-model="searchQuery"
          class="cds--search-input"
          type="text"
          role="combobox"
          :aria-label="$t('command_palette.label')"
          aria-autocomplete="list"
          :aria-expanded="visibleItems.length > 0"
          :aria-controls="visibleItems.length ? listId : undefined"
          :aria-activedescendant="
            activeItem ? optionId(activeIndex) : undefined
          "
          :placeholder="$t('command_palette.placeholder')"
          maxlength="512"
          spellcheck="false"
          autocomplete="off"
          autofocus
          @keydown="onSearchKeyDown"
        />
      </div>
      <UiIconButton
        :label="$t('command_palette.close')"
        :icon="XMarkIcon"
        size="lg"
        @click="isCommandOpen = false"
      />
    </div>

    <div v-if="localAlertMessage" class="command-palette__feedback">
      <UiAlert tone="danger">
        <div class="command-palette__feedback-content">
          <span>{{ localAlertMessage }}</span>
          <UiIconButton
            :label="$t('command_palette.errors.dismiss')"
            :icon="XMarkIcon"
            size="sm"
            @click="localAlertMessage = null"
          />
        </div>
      </UiAlert>
    </div>
    <div
      class="command-palette__results"
      role="region"
      :aria-label="$t('command_palette.result_region')"
      :tabindex="visibleItems.length ? 0 : undefined"
    >
      <p v-if="searchFailed" role="alert" class="command-palette__message">
        {{ $t("command_palette.errors.search_failed") }}
      </p>
      <p v-else-if="isLoading" role="status" class="command-palette__message">
        {{ $t("command_palette.searching") }}
      </p>
      <p v-else-if="!visibleItems.length" class="command-palette__message">
        {{ $t("command_palette.empty_state") }}
      </p>
      <div
        v-if="visibleItems.length"
        :id="listId"
        role="listbox"
        :aria-label="$t('command_palette.matches')"
      >
        <div
          v-for="group in groups"
          :key="group.name"
          role="group"
          :aria-label="$t(`command_palette.sections.${group.name}`)"
        >
          <p class="command-palette__group" aria-hidden="true">
            {{ $t(`command_palette.sections.${group.name}`) }}
          </p>
          <div
            v-for="row in group.rows"
            :id="optionId(row.index)"
            :key="row.index"
            role="option"
            :aria-selected="activeIndex === row.index"
            class="command-palette__option"
            @mouseenter="activeIndex = row.index"
            @mousedown.prevent
            @click="selectItem(row.item)"
          >
            <component :is="getHitIcon(row.item)" aria-hidden="true" />
            <div class="command-palette__details">
              <span>{{ row.label }}</span>
              <span
                v-if="row.description"
                class="command-palette__description"
                >{{ row.description }}</span
              >
            </div>
            <span class="command-palette__type">{{ row.type }}</span>
          </div>
        </div>
      </div>
      <UiButton
        v-if="hasMore"
        variant="ghost"
        :disabled="isLoading"
        class="command-palette__more"
        @click="loadMore"
      >
        {{ $t("command_palette.more") }}
      </UiButton>
    </div>

    <p v-if="filtersOpen" :id="filtersId" class="command-palette__filters">
      {{ $t("command_palette.advanced_search.description") }}
      <code>entity_id:E101</code>, <code>event:type</code>,
      <code>modality:vision</code>
    </p>
    <footer class="command-palette__footer">
      <div class="command-palette__keys" aria-hidden="true">
        <span
          ><kbd>↑</kbd> <kbd>↓</kbd>
          {{ $t("command_palette.footer.navigate") }}</span
        >
        <span><kbd>↵</kbd> {{ $t("command_palette.footer.select") }}</span>
        <span><kbd>Esc</kbd> {{ $t("command_palette.footer.close") }}</span>
      </div>
      <div class="command-palette__actions">
        <UiButton
          v-if="
            activeItem &&
            'isHistoryItem' in activeItem &&
            activeItem.isHistoryItem
          "
          size="sm"
          variant="ghost"
          @click="removeActiveHistory"
          >{{ $t("command_palette.tooltips.remove_trace") }}</UiButton
        >
        <UiButton
          size="sm"
          variant="ghost"
          :aria-expanded="filtersOpen"
          :aria-controls="filtersOpen ? filtersId : undefined"
          @click="filtersOpen = !filtersOpen"
          >{{ $t("command_palette.advanced_search.title") }}</UiButton
        >
      </div>
    </footer>
  </UiDialog>

  <UploadStagingModal
    :is-open="isStagingModalOpen"
    :staging-data="activeStagingData"
    @close="isStagingModalOpen = false"
    @success="onUploadSuccess"
  />

  <UiDialog
    :open="isSuccessModalOpen"
    :title="$t('storage.upload.success_title')"
    @close="isSuccessModalOpen = false"
  >
    <div class="flex flex-col items-center text-center space-y-4 py-2">
      <div
        class="p-3 bg-success-subtle rounded-full text-success border border-success"
      >
        <CheckCircleIcon class="w-10 h-10" />
      </div>
      <div>
        <p class="text-sm text-muted">
          {{ $t("storage.upload.success_desc") }}
        </p>
      </div>
      <div
        class="w-full bg-canvas rounded-xl p-3 border border-border/60 font-mono text-xs text-muted break-all select-all"
      >
        {{ finalUploadedKey }}
      </div>
    </div>

    <template #footer>
      <UiButton variant="primary" @click="isSuccessModalOpen = false">
        {{ $t("storage.upload.success_btn") }}
      </UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.command-palette__header {
  display: flex;
  flex: none;
  border-block-end: 1px solid var(--cds-border-subtle-01);
}

.command-palette__header .cds--search-input {
  border-block-end: 0;
}

.command-palette__feedback {
  padding: var(--ui-space-03) var(--ui-space-05) 0;
}

.command-palette__feedback-content {
  display: flex;
  align-items: center;
  gap: var(--ui-space-03);
}

.command-palette__results {
  flex: 1;
  min-block-size: 0;
  overflow: auto;
  overscroll-behavior: contain;
}

.command-palette__results:focus-visible {
  outline: 2px solid var(--cds-focus);
  outline-offset: -2px;
}

.command-palette__group,
.command-palette__message {
  padding: var(--ui-space-03) var(--ui-space-05);
  color: var(--cds-text-secondary);
  font-size: 0.75rem;
}

.command-palette__option {
  display: grid;
  grid-template-columns: 1rem minmax(0, 1fr) max-content;
  align-items: center;
  gap: var(--ui-space-05);
  min-block-size: var(--ui-shell-height);
  padding: var(--ui-space-03) var(--ui-space-05);
  border-inline-start: 2px solid transparent;
  cursor: pointer;
  font-size: 0.875rem;
}

.command-palette__option:is(:hover, [aria-selected="true"]) {
  border-inline-start-color: var(--cds-border-interactive);
  background: var(--cds-layer-selected-01);
}

.command-palette__option > svg {
  inline-size: 1rem;
  block-size: 1rem;
  color: var(--cds-icon-secondary);
}

.command-palette__details {
  display: grid;
  min-inline-size: 0;
}

.command-palette__details > span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-palette__description,
.command-palette__type,
.command-palette__filters,
.command-palette__keys {
  color: var(--cds-text-secondary);
  font-size: 0.75rem;
}

.command-palette__more {
  margin: var(--ui-space-03) var(--ui-space-05);
}

.command-palette__footer,
.command-palette__filters {
  flex: none;
  border-block-start: 1px solid var(--cds-border-subtle-01);
  background: var(--cds-layer-02);
}

.command-palette__footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--ui-space-03);
  padding: var(--ui-space-03) var(--ui-space-05);
}

.command-palette__filters {
  padding: var(--ui-space-03) var(--ui-space-05);
}

.command-palette__keys,
.command-palette__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--ui-space-03);
}

.command-palette__keys kbd {
  padding: 0 0.25rem;
  border: 1px solid var(--cds-border-subtle-02);
  font-family: var(--ui-font-mono);
}

@media (width < 42rem) {
  .command-palette__option {
    gap: var(--ui-space-03);
  }
}
</style>

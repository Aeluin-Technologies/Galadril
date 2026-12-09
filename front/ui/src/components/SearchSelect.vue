<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import {
  ComboboxRoot,
  ComboboxAnchor,
  ComboboxInput,
  ComboboxTrigger,
  ComboboxPortal,
  ComboboxContent,
  ComboboxViewport,
  ComboboxItem,
  ComboboxItemIndicator,
  ComboboxEmpty,
} from "reka-ui";
import {
  CheckIcon,
  ChevronDownIcon,
  InformationCircleIcon,
} from "@heroicons/vue/20/solid";
import Field from "./Field.vue";
import Tooltip from "./Tooltip.vue";
const props = withDefaults(
  defineProps<{
    label: string;
    searchLabel: string;
    emptyLabel: string;
    options: readonly {
      value: string;
      label: string;
      description?: string;
      group?: string;
      disabled?: boolean;
    }[];
    multiple?: boolean;
    disabled?: boolean;
  }>(),
  { multiple: false },
);
const model = defineModel<string | string[]>({ required: true });
const query = ref("");
const open = ref(false);
const anchor = ref<HTMLElement | null>(null);
const hints = reactive(new Map<string, HTMLElement>());
const portalTarget = computed(() => {
  const parent = anchor.value?.closest("dialog, cds-modal-body");
  return parent && parent instanceof HTMLElement ? parent : undefined;
});
const filtered = computed(() => {
  const searchTerm = query.value.trim().toLocaleLowerCase();
  if (!searchTerm) return props.options;

  return props.options.filter((option) =>
    (option.label + " " + (option.description ?? ""))
      .toLocaleLowerCase()
      .includes(searchTerm),
  );
});

const groups = computed(() => {
  const result = new Map<string, Array<(typeof props.options)[number]>>();
  for (const option of filtered.value) {
    const group = option.group ?? "";
    const items = result.get(group);
    if (items) items.push(option);
    else result.set(group, [option]);
  }
  return [...result];
});
const labelText = computed(
  () =>
    props.options
      .filter((option) =>
        Array.isArray(model.value)
          ? model.value.includes(option.value)
          : option.value === model.value,
      )
      .map((option) => option.label)
      .join(", ") || props.label,
);
const update = (value: unknown) => {
  if (
    props.multiple &&
    Array.isArray(value) &&
    value.every((item) => typeof item === "string")
  )
    model.value = value;
  else if (!props.multiple && typeof value === "string") model.value = value;
};

const hint = (id: string, element: unknown) => {
  if (element instanceof HTMLElement && hints.get(id) !== element)
    hints.set(id, element);
  else if (element === null) hints.delete(id);
};
</script>
<template>
  <Field :label="label" v-slot="field">
    <div ref="anchor">
      <ComboboxRoot
        v-model:open="open"
        ignore-filter
        :model-value="model"
        :multiple="multiple"
        :disabled="disabled"
        @update:model-value="update"
        @update:open="query = ''"
      >
        <ComboboxAnchor as-child>
          <ComboboxTrigger
            role="combobox"
            :id="field.id"
            :aria-label="label"
            class="flex min-h-10 w-full items-center justify-between gap-2 rounded-control border border-border-control bg-surface px-3 text-start text-ui text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus disabled:opacity-50"
          >
            <span class="truncate">{{ labelText }}</span
            ><ChevronDownIcon class="size-4 shrink-0" aria-hidden="true" />
          </ComboboxTrigger>
        </ComboboxAnchor>
        <ComboboxPortal :to="portalTarget">
          <ComboboxContent
            @escape-key-down.prevent.stop="open = false"
            position="popper"
            :side-offset="6"
            :collision-padding="8"
            class="z-50 w-80 max-w-[calc(100vw-1rem)] rounded-panel border border-border bg-surface p-2 text-ui text-foreground shadow-popover"
          >
            <ComboboxInput
              v-model="query"
              :aria-label="searchLabel"
              :placeholder="searchLabel"
              class="mb-2 h-10 w-full rounded-control border border-border-control bg-surface px-3 focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus"
            />
            <ComboboxViewport class="max-h-64 overflow-auto">
              <ComboboxEmpty class="p-3 text-muted">{{
                emptyLabel
              }}</ComboboxEmpty>
              <template v-for="[group, options] in groups" :key="group">
                <p
                  v-if="group"
                  role="presentation"
                  class="px-3 pt-2 text-xs font-semibold text-muted"
                >
                  {{ group }}
                </p>
                <ComboboxItem
                  v-for="option in options"
                  :key="option.value"
                  :value="option.value"
                  :disabled="option.disabled"
                  :text-value="option.label"
                  class="relative flex min-h-10 cursor-default select-none items-center gap-2 rounded-control py-2 ps-3 pe-9 outline-none data-[highlighted]:bg-primary-subtle data-[highlighted]:text-primary-foreground"
                >
                  <span>{{ option.label }}</span>
                  <span
                    v-if="option.description"
                    :ref="(el) => hint(option.value, el)"
                    aria-hidden="true"
                    ><InformationCircleIcon class="size-4 text-muted"
                  /></span>
                  <span v-if="option.description" class="sr-only">{{
                    option.description
                  }}</span>
                  <ComboboxItemIndicator class="absolute end-2"
                    ><CheckIcon class="size-4" aria-hidden="true"
                  /></ComboboxItemIndicator>
                </ComboboxItem>
              </template>
            </ComboboxViewport>
          </ComboboxContent>
        </ComboboxPortal>
      </ComboboxRoot>
      <Tooltip
        v-for="option in filtered.filter((item) => item.description)"
        :key="option.value"
        :target="hints.get(option.value) ?? null"
        :text="option.description ?? ''"
      />
    </div>
  </Field>
</template>

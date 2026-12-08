<script setup lang="ts">
import Evidence from "../../../components/explorer/Evidence.vue";
import Neighbourhood from "../../../components/explorer/Neighbourhood.vue";
import ObjectInspector from "../../../components/explorer/ObjectInspector.vue";
import Timeline from "../../../components/explorer/Timeline.vue";
import {
  byId,
  collections,
  findObjects,
  objectLabels,
  objects,
} from "../../../components/explorer/knowledge";
import type { KnowledgeCollection } from "../../../components/explorer/knowledge";
import { company } from "../../../data/company";

const route = useRoute();
const router = useRouter();
const links = [
  { id: "table", label: "Objects" },
  { id: "graph", label: "Graph" },
  { id: "timeline", label: "Timeline" },
  { id: "evidence", label: "Evidence" },
  { id: "collections", label: "Collections" },
];
const types = Object.entries(objectLabels).map(([value, label]) => ({
  value,
  label,
  count: objects.filter((object) => object.type === value).length,
}));
const typeOptions = [{ value: "", label: "All types" }, ...types];
const sortOptions = [
  { value: "name", label: "Name, A–Z" },
  { value: "reverse", label: "Name, Z–A" },
  { value: "type", label: "Object type" },
];
const sort = ref<"name" | "reverse" | "type">("name");
const activeInspector = ref(false);
const saveOpen = ref(false);
const collectionName = ref("");
const localCollections = useState<KnowledgeCollection[]>(
  "explorer-collections",
  () => [],
);
const availableCollections = computed(() => [
  ...collections,
  ...localCollections.value,
]);

const read = (key: string) => {
  const value = route.query[key];
  return typeof value === "string" ? value : "";
};
const change = (values: Record<string, string>, replace = false) => {
  const query = { ...route.query };
  for (const [key, value] of Object.entries(values)) {
    if (value) query[key] = value;
    else delete query[key];
  }
  return replace ? router.replace({ query }) : router.push({ query });
};
const view = computed(
  () => links.find(({ id }) => id === read("view"))?.id ?? "table",
);
const query = computed({
  get: () => read("q"),
  set: (value) => {
    void change({ q: value }, true);
  },
});
const objectType = computed({
  get: () => read("type"),
  set: (value) => {
    void change({ type: value }, true);
  },
});
const selectExplorerView = (value: string) => {
  const match = links.find((tab) => tab.id === value);
  if (match) void navigateTo({ query: { ...route.query, view: match.id } });
};

const activeCollection = computed(() =>
  availableCollections.value.find(({ id }) => id === read("collection")),
);
const results = computed(() =>
  findObjects({
    type: objectType.value,
    query: query.value,
    sort: sort.value,
    members: activeCollection.value?.members,
  }),
);
const selectedObject = computed(
  () =>
    byId.get(read("object")) ??
    results.value.find(({ id }) => id === "lyon") ??
    results.value.at(0),
);
const select = (id: string, inspect = false) => {
  void change({ object: id, document: "" });
  activeInspector.value = inspect || activeInspector.value;
};
const showCollection = (id: string) => {
  void change({
    collection: id,
    view: "table",
    q: "",
    type: "",
    object: "",
    document: "",
  });
};
const saveCollection = () => {
  const name = collectionName.value.trim();
  if (!name || !results.value.length) return;
  const id = `session-${localCollections.value.length + 1}`;
  localCollections.value = [
    ...localCollections.value,
    { id, name, members: results.value.map((object) => object.id) },
  ];
  collectionName.value = "";
  saveOpen.value = false;
  void change({ view: "collections" });
};
</script>

<template>
  <div class="space-y-5">
    <UiPageHeader
      title="Object & Knowledge Explorer"
      :description="`Explore ${company.name} objects, follow relationships and review the evidence behind each state.`"
    >
      <template #actions>
        <UiButton
          variant="secondary"
          :disabled="!results.length"
          @click="saveOpen = true"
          >Save result set</UiButton
        >
      </template>
    </UiPageHeader>

    <UiTabs
      :model-value="view"
      label="Explorer views"
      :options="links.map((tab) => ({ value: tab.id, label: tab.label }))"
      @update:model-value="selectExplorerView"
    />

    <section
      v-if="view === 'table'"
      aria-labelledby="catalog-heading"
      class="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(12rem,1fr)_minmax(0,4fr)]"
    >
      <aside class="min-w-0 bg-surface p-4" aria-labelledby="type-heading">
        <h2 id="type-heading" class="mb-3 font-semibold">Object types</h2>
        <ul class="flex flex-wrap gap-2 xl:flex-col">
          <li v-for="type in types" :key="type.value">
            <UiButton
              size="sm"
              variant="ghost"
              align="start"
              :aria-pressed="objectType === type.value"
              @click="objectType = objectType === type.value ? '' : type.value"
            >
              {{ type.label }}
              <span class="ms-1 font-mono text-ui-meta">{{ type.count }}</span>
            </UiButton>
          </li>
        </ul>
      </aside>

      <div class="min-w-0 bg-surface">
        <header class="space-y-4 border-b border-border p-4">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h2 id="catalog-heading" class="ui-heading-section">
              {{ activeCollection?.name ?? "Object catalog" }}
            </h2>
            <button
              v-if="activeCollection"
              type="button"
              class="cds--link"
              @click="showCollection('')"
            >
              Clear collection
            </button>
          </div>
          <div
            class="grid gap-3 md:grid-cols-[minmax(0,2fr)_minmax(9rem,1fr)_minmax(9rem,1fr)]"
          >
            <UiSearch
              v-model="query"
              label="Search objects"
              placeholder="Name, identifier or property"
            />
            <UiSelect
              v-model="objectType"
              label="Object type"
              :options="typeOptions"
            />
            <UiSelect v-model="sort" label="Sort by" :options="sortOptions" />
          </div>
          <p aria-live="polite" class="text-ui-meta text-muted">
            {{ results.length }}
            {{ results.length === 1 ? "object" : "objects" }}
          </p>
        </header>
        <div
          v-if="results.length"
          role="region"
          aria-label="Scrollable object catalog"
          tabindex="0"
          class="overflow-x-auto"
        >
          <UiTable>
            <caption class="sr-only">
              Objects in the current selection
            </caption>
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Type</th>
                <th scope="col">Classification</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="object in results"
                :key="object.id"
                :class="{
                  'cds--data-table--selected': read('object') === object.id,
                }"
              >
                <th scope="row">
                  <button
                    type="button"
                    class="cds--link text-start"
                    @click="select(object.id, true)"
                  >
                    {{ object.name }}
                  </button>
                </th>
                <td>{{ objectLabels[object.type] }}</td>
                <td>{{ object.detail }}</td>
                <td>
                  <NuxtLink
                    class="cds--link"
                    :to="{
                      query: {
                        ...route.query,
                        view: 'graph',
                        object: object.id,
                      },
                    }"
                    :aria-label="`Open graph for ${object.name}`"
                    >Open graph</NuxtLink
                  >
                </td>
              </tr>
            </tbody>
          </UiTable>
        </div>
        <UiEmptyState
          v-else
          title="No matching objects"
          description="Change the type filter or enter a different search term."
        >
          <UiButton variant="ghost" @click="change({ type: '', q: '' })"
            >Reset filters</UiButton
          >
        </UiEmptyState>
      </div>
    </section>

    <section
      v-else-if="view === 'collections'"
      aria-labelledby="collections-heading"
      class="min-w-0 bg-surface"
    >
      <h2
        id="collections-heading"
        class="ui-heading-section border-b border-border p-4"
      >
        Object collections
      </h2>
      <ul class="divide-y divide-border">
        <li
          v-for="item in availableCollections"
          :key="item.id"
          class="flex flex-wrap items-center justify-between gap-3 p-4"
        >
          <div>
            <p class="font-semibold">{{ item.name }}</p>
            <p class="mt-1 text-ui text-muted">
              {{ item.members.length }} objects ·
              {{
                item.id.startsWith("session-")
                  ? "This demo session"
                  : "Shared demo collection"
              }}
            </p>
          </div>
          <UiButton
            variant="secondary"
            size="sm"
            :aria-label="`Open ${item.name}`"
            @click="showCollection(item.id)"
            >Open collection</UiButton
          >
        </li>
      </ul>
    </section>

    <template v-else-if="selectedObject">
      <div
        class="flex flex-wrap items-end justify-between gap-3 border border-border bg-surface p-4"
      >
        <div>
          <p class="text-ui-meta text-muted">Current object</p>
          <p class="font-semibold">{{ selectedObject.name }}</p>
        </div>
        <UiButton variant="secondary" size="sm" @click="activeInspector = true"
          >Inspect object</UiButton
        >
      </div>
      <Neighbourhood
        v-if="view === 'graph'"
        :object="selectedObject"
        @select="select"
      />
      <Timeline
        v-else-if="view === 'timeline'"
        :object="selectedObject"
        @evidence="
          change({
            view: 'evidence',
            object: selectedObject.id,
            document: $event,
          })
        "
      />
      <Evidence
        v-else
        :object="selectedObject"
        :document-id="read('document')"
        @select="change({ document: $event })"
      />
    </template>
    <UiEmptyState
      v-else
      title="No object selected"
      description="Open the object catalog to choose an object for this view."
    />

    <ObjectInspector
      v-if="selectedObject"
      v-model:open="activeInspector"
      :object="selectedObject"
      @select="select"
    />

    <UiCarbonModal
      v-model:open="saveOpen"
      title="Save object collection"
      description="Store the current result set for reuse during this demo session."
      confirm-label="Save collection"
      :confirm-disabled="!collectionName.trim()"
      @submit="saveCollection"
    >
      <UiInput
        v-model="collectionName"
        label="Collection name"
        data-modal-primary-focus
        data-dialog-primary-focus
        autofocus
        required
      />
    </UiCarbonModal>
  </div>
</template>

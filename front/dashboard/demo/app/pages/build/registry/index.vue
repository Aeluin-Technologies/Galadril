<script setup lang="ts">
import RegistryReview from "../../../components/registry/RegistryReview.vue";
import {
  registryChanges,
  registryResources,
  reviewLabels,
} from "../../../components/registry/registry";
import type { ReviewState } from "../../../components/registry/registry";

const route = useRoute();

useHead({ title: "Registry · Galadril Studio Demo" });

const sections = [
  "Resources",
  "Changes",
  "History",
  "Dependencies",
  "Releases",
] as const;
const section = ref<(typeof sections)[number]>("Resources");
const selectSection = (value: string) => {
  const match = sections.find((item) => item === value);
  if (match) section.value = match;
};
const query = ref("");
const kind = ref("all");
const branch = ref("main");
const inspected = ref("");
const inspectorOpen = ref(false);

const resources = computed(() => {
  const keyword = query.value.trim().toLocaleLowerCase();
  return registryResources.filter(
    (resource) =>
      (kind.value === "all" || resource.kind === kind.value) &&
      [resource.name, resource.id, resource.owner].some((value) =>
        value.toLocaleLowerCase().includes(keyword),
      ),
  );
});

const branches = [
  { label: "main", value: "main" },
  ...registryChanges.map((change) => ({
    label: change.branch,
    value: change.branch,
  })),
];
const states = reactive(
  Object.fromEntries<ReviewState>(
    registryChanges.map((change) => [change.id, change.state]),
  ),
);
const selectedChange = computed(() =>
  registryChanges.find((change) => change.branch === branch.value),
);
const currentState = computed({
  get: () =>
    (selectedChange.value ? states[selectedChange.value.id] : undefined) ??
    "draft",
  set: (value: ReviewState) => {
    if (selectedChange.value) states[selectedChange.value.id] = value;
  },
});
const resource = computed(() =>
  registryResources.find(({ id }) => id === inspected.value),
);
const dependents = computed(() =>
  registryResources.filter(({ dependencies }) =>
    dependencies.includes(inspected.value),
  ),
);
const resourceName = (id: string) =>
  registryResources.find((candidate) => candidate.id === id)?.name ?? id;
const dependencies = registryResources.map((item) => ({
  ...item,
  upstream: item.dependencies.map(resourceName).join(", "),
  downstream: registryResources
    .filter((candidate) => candidate.dependencies.includes(item.id))
    .map(({ name }) => name)
    .join(", "),
}));
const releases = computed(() =>
  registryChanges.filter(
    ({ id }) => states[id] === "published" || states[id] === "deployed",
  ),
);

const openReview = (name: string) => {
  branch.value = name;
  section.value = "Changes";
};

const inspect = (id: string) => {
  inspected.value = id;
  inspectorOpen.value = true;
};

watch(
  () => route.query.resource,
  (id) => {
    if (
      typeof id === "string" &&
      registryResources.some((item) => item.id === id)
    )
      inspect(id);
  },
  { immediate: true },
);
</script>

<template>
  <div class="mx-auto max-w-[105rem] space-y-6 p-4 sm:p-6 lg:p-8">
    <UiPageHeader
      eyebrow="Build"
      title="Registry"
      description="Review related changes across ontologies, pipelines and dashboards."
    >
      <template #actions>
        <UiSelect
          v-model="branch"
          label="Registry branch"
          :options="branches"
        />
      </template>
    </UiPageHeader>

    <UiTabs
      :model-value="section"
      :options="sections.map((item) => ({ value: item, label: item }))"
      label="Registry views"
      @update:model-value="selectSection"
    />

    <section
      v-if="section === 'Resources'"
      aria-label="Registry resources"
      class="bg-layer"
    >
      <div class="grid gap-3 p-4 sm:grid-cols-[minmax(0,1fr)_15rem]">
        <UiSearch
          v-model="query"
          label="Find resources"
          placeholder="Search by name, ID or owner"
        />
        <UiSelect
          v-model="kind"
          label="Resource type"
          :options="[
            { label: 'All types', value: 'all' },
            { label: 'Ontology', value: 'Ontology' },
            { label: 'Pipeline', value: 'Pipeline' },
            { label: 'Dashboard', value: 'Dashboard' },
          ]"
        />
      </div>
      <div v-if="resources.length" class="overflow-x-auto">
        <UiTable>
          <caption class="sr-only">
            Resources on
            {{
              branch
            }}
          </caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Type</th>
              <th scope="col">Owner</th>
              <th scope="col">Revision</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in resources" :key="item.id">
              <th scope="row">
                <UiButton
                  variant="ghost"
                  align="start"
                  size="sm"
                  @click="inspect(item.id)"
                  >{{ item.name }}</UiButton
                >
              </th>
              <td>{{ item.kind }}</td>
              <td>{{ item.owner }}</td>
              <td class="font-mono">{{ item.revision }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
      <UiEmptyState
        v-else
        title="No resources match"
        description="Try a different search or resource type."
      />
    </section>

    <div
      v-else-if="section === 'Changes'"
      class="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(15rem,1fr)_minmax(0,4fr)]"
    >
      <nav class="bg-layer" aria-label="Open change proposals">
        <h2 class="border-b border-layer-border p-4 text-ui font-semibold">
          Change proposals
        </h2>
        <ul class="divide-y divide-layer-border">
          <li v-for="change in registryChanges" :key="change.id">
            <UiButton
              variant="ghost"
              align="start"
              :aria-pressed="branch === change.branch"
              class="w-full max-w-none"
              @click="openReview(change.branch)"
              >{{ change.name }}</UiButton
            >
            <p class="px-4 pb-3 font-mono text-ui-meta text-muted">
              {{ change.to }} ·
              {{ reviewLabels[states[change.id] ?? change.state] }}
            </p>
          </li>
        </ul>
      </nav>
      <div class="min-w-0 bg-layer p-4 sm:p-6">
        <KeepAlive>
          <RegistryReview
            v-if="selectedChange"
            :key="selectedChange.id"
            v-model:state="currentState"
            :change="selectedChange"
          />
        </KeepAlive>
        <UiEmptyState
          v-if="!selectedChange"
          title="Select a review"
          description="Open a proposal to compare its revisions and review affected resources."
        />
      </div>
    </div>

    <section
      v-else-if="section === 'History'"
      class="overflow-x-auto bg-layer"
      aria-label="Registry history"
    >
      <UiTable>
        <caption class="sr-only">
          Prepared Registry revisions
        </caption>
        <thead>
          <tr>
            <th scope="col">Revision</th>
            <th scope="col">Change</th>
            <th scope="col">Branch</th>
            <th scope="col">Date</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="item in [...registryChanges].sort((a, b) =>
              b.submitted.localeCompare(a.submitted),
            )"
            :key="item.id"
          >
            <th scope="row" class="font-mono">{{ item.to }}</th>
            <td>
              <UiButton
                variant="ghost"
                align="start"
                size="sm"
                @click="openReview(item.branch)"
                >{{ item.name }}</UiButton
              >
            </td>
            <td class="font-mono">{{ item.branch }}</td>
            <td>
              <time :datetime="item.submitted">{{ item.submitted }}</time>
            </td>
          </tr>
          <tr>
            <th scope="row" class="font-mono">r024</th>
            <td>November baseline</td>
            <td class="font-mono">main</td>
            <td>2026-11-14</td>
          </tr>
        </tbody>
      </UiTable>
    </section>

    <section
      v-else-if="section === 'Dependencies'"
      aria-label="Dependency impact"
      class="overflow-x-auto bg-layer"
    >
      <UiTable>
        <caption class="sr-only">
          Dependencies within the sales workspace
        </caption>
        <thead>
          <tr>
            <th scope="col">Resource</th>
            <th scope="col">Consumes</th>
            <th scope="col">Used by</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in dependencies" :key="item.id">
            <th scope="row">
              <UiButton
                variant="ghost"
                align="start"
                size="sm"
                @click="inspect(item.id)"
                >{{ item.name }}</UiButton
              >
            </th>
            <td>{{ item.upstream || "No dependencies" }}</td>
            <td>{{ item.downstream || "No dependents" }}</td>
          </tr>
        </tbody>
      </UiTable>
    </section>

    <section v-else aria-label="Demo releases" class="bg-layer">
      <UiEmptyState
        v-if="!releases.length"
        title="No demo releases yet"
        description="Validate and publish a change to preview a release in this session."
      >
        <template #actions
          ><UiButton variant="secondary" @click="section = 'Changes'"
            >View changes</UiButton
          ></template
        >
      </UiEmptyState>
      <div v-else class="overflow-x-auto">
        <UiTable>
          <caption class="sr-only">
            Locally simulated publications and deployments
          </caption>
          <thead>
            <tr>
              <th scope="col">Revision</th>
              <th scope="col">Change</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in releases" :key="item.id">
              <th scope="row" class="font-mono">{{ item.to }}</th>
              <td>
                <UiButton
                  variant="ghost"
                  align="start"
                  size="sm"
                  @click="openReview(item.branch)"
                  >{{ item.name }}</UiButton
                >
              </td>
              <td>{{ reviewLabels[states[item.id] ?? item.state] }}</td>
            </tr>
          </tbody>
        </UiTable>
      </div>
    </section>

    <UiInspector
      v-model:open="inspectorOpen"
      :title="resource?.name ?? 'Resource details'"
    >
      <div v-if="resource" class="space-y-5 p-4">
        <div>
          <p class="font-mono text-ui-meta text-muted">
            {{ resource.revision }} · {{ resource.kind }}
          </p>
          <p class="mt-2 text-ui">{{ resource.summary }}</p>
          <NuxtLink
            v-if="resource.kind === 'Dashboard'"
            :to="`/analyze/dashboards/${resource.id}`"
            class="cds--link mt-3"
            >Open dashboard</NuxtLink
          >
        </div>
        <section>
          <h3 class="text-ui font-semibold">Dependencies</h3>
          <p
            v-if="!resource.dependencies.length"
            class="mt-2 text-ui text-muted"
          >
            No upstream dependencies.
          </p>
          <ul v-else class="mt-2 space-y-1">
            <li v-for="id in resource.dependencies" :key="id">
              <UiButton variant="ghost" size="sm" @click="inspect(id)">{{
                registryResources.find((item) => item.id === id)?.name ?? id
              }}</UiButton>
            </li>
          </ul>
        </section>
        <section>
          <h3 class="text-ui font-semibold">Affected resources</h3>
          <p v-if="!dependents.length" class="mt-2 text-ui text-muted">
            No resources depend on this revision.
          </p>
          <ul v-else class="mt-2 space-y-1">
            <li v-for="item in dependents" :key="item.id">
              <UiButton variant="ghost" size="sm" @click="inspect(item.id)">{{
                item.name
              }}</UiButton>
            </li>
          </ul>
        </section>
        <section>
          <h3 class="text-ui font-semibold">Related reviews</h3>
          <ul class="mt-2 space-y-1">
            <li
              v-for="item in registryChanges.filter((change) =>
                change.resources.includes(resource?.id ?? ''),
              )"
              :key="item.id"
            >
              <UiButton
                variant="ghost"
                size="sm"
                @click="
                  inspectorOpen = false;
                  openReview(item.branch);
                "
                >{{ item.name }}</UiButton
              >
            </li>
          </ul>
        </section>
      </div>
    </UiInspector>
  </div>
</template>

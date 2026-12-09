<script setup lang="ts">
import { destinations, workspaces } from "~/data/navigation";

const route = useRoute();
const searchOpen = ref(false);
const pengoloOpen = ref(false);
const query = ref("");
const activeWorkspace = computed(() =>
  workspaces.find(
    ({ label }) => route.path.split("/")[1] === label.toLowerCase(),
  ),
);
const results = computed(() => {
  const term = query.value.trim().toLowerCase();
  return destinations.filter(({ title, description }) =>
    `${title} ${description}`.toLowerCase().includes(term),
  );
});

const openSearch = () => {
  query.value = "";
  searchOpen.value = true;
};

const navigate = async (target: string) => {
  searchOpen.value = false;
  await navigateTo(target);
};

const openFirstResult = () => {
  const first = results.value[0];
  if (first) void navigate(first.to);
};

const onShortcut = (event: KeyboardEvent) => {
  if (event.key.toLowerCase() !== "k" || !(event.metaKey || event.ctrlKey))
    return;
  event.preventDefault();
  if (!searchOpen.value) openSearch();
};
onMounted(() => window.addEventListener("keydown", onShortcut));
onBeforeUnmount(() => window.removeEventListener("keydown", onShortcut));
</script>

<template>
  <a class="demo-skip" href="#demo-main">Skip to content</a>
  <UiShellHeader>
    <NuxtLink class="demo-brand" to="/">Galadril Studio</NuxtLink>
    <nav class="demo-workspaces" aria-label="Studio workspaces">
      <NuxtLink
        v-for="group in workspaces"
        :key="group.label"
        :to="group.items[0].to"
        :aria-current="activeWorkspace === group ? 'true' : undefined"
        >{{ group.label }}</NuxtLink
      >
    </nav>
    <template #actions>
      <UiSearchTrigger
        label="Search the demo ⌘ K"
        prompt="Search the demo"
        shortcut="⌘ K"
        :open="searchOpen"
        @click="openSearch"
      />
      <button
        class="demo-pengolo"
        type="button"
        :aria-expanded="pengoloOpen"
        aria-controls="demo-pengolo-panel"
        @click="pengoloOpen = true"
      >
        Pengolo
      </button>
    </template>
  </UiShellHeader>
  <div class="demo-context">
    <strong>Demonstration workspace</strong>
    <span>Synthetic data · No connection to live services</span>
  </div>
  <nav
    v-if="activeWorkspace"
    class="demo-subnav"
    :aria-label="activeWorkspace.label"
  >
    <NuxtLink
      v-for="item in activeWorkspace.items"
      :key="item.to"
      :to="item.to"
      :aria-current="
        route.path.startsWith(item.to)
          ? route.path === item.to
            ? 'page'
            : 'true'
          : undefined
      "
      >{{ item.title }}</NuxtLink
    >
  </nav>

  <main id="demo-main" tabindex="-1" class="demo-main">
    <NuxtPage />
  </main>

  <UiDialog
    v-model:open="searchOpen"
    title="Search the demo"
    presentation="command"
    size="wide"
  >
    <form class="demo-search" @submit.prevent="openFirstResult">
      <UiInput v-model="query" autofocus label="Search destinations" />
      <ul v-if="results.length" class="demo-search-results">
        <li v-for="item in results" :key="item.to">
          <NuxtLink :to="item.to" @click="searchOpen = false">
            <strong>{{ item.title }}</strong>
            <span>{{ item.description }}</span>
          </NuxtLink>
        </li>
      </ul>
      <p v-else role="status">No matching destinations.</p>
    </form>
  </UiDialog>

  <UiInspector
    id="demo-pengolo-panel"
    v-model:open="pengoloOpen"
    title="Pengolo"
    close-label="Close Pengolo"
  >
    <div class="p-4">
      <p>Follow evidence in the Meridian Supply scenario.</p>
      <ul class="demo-entry-points">
        <li>
          <NuxtLink
            to="/explore/sources/sales-ledger"
            @click="pengoloOpen = false"
            >Sales ledger</NuxtLink
          >
        </li>
        <li>
          <NuxtLink
            to="/explore/objects?object=lyon&view=evidence"
            @click="pengoloOpen = false"
            >Lyon provenance</NuxtLink
          >
        </li>
        <li>
          <NuxtLink to="/operate/runs/run-1048" @click="pengoloOpen = false"
            >Sales ingestion run</NuxtLink
          >
        </li>
      </ul>
    </div>
  </UiInspector>
</template>

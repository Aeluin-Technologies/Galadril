<script setup lang="ts">
import { ChartBarIcon } from "@heroicons/vue/24/outline";
const route = useRoute();
const workspaces = [
  { path: "/pengolo/library", label: "library" },
  { path: "/ontology", label: "registry" },
  { path: "/pipeline", label: "pipeline" },
  { path: "/analytics", label: "analytics" },
  { path: "/builder", label: "builder" },
  { path: "/marketplace", label: "marketplace" },
] as const;
const isActive = (path: string) =>
  route.path === path || route.path.startsWith(`${path}/`);

const isCommandOpen = useState("global-command-bar", () => false);

const handleGlobalKeys = (e: KeyboardEvent) => {
  if ((e.metaKey || e.ctrlKey) && e.key === "k") {
    e.preventDefault();
    e.stopImmediatePropagation();
    isCommandOpen.value = !isCommandOpen.value;
  }
};

onMounted(() => {
  window.addEventListener("keydown", handleGlobalKeys);
});

onUnmounted(() => {
  window.removeEventListener("keydown", handleGlobalKeys);
});
</script>

<template>
  <div
    class="h-dvh w-full bg-canvas overflow-hidden flex flex-col font-sans antialiased text-foreground"
  >
    <a
      href="#studio-main"
      class="sr-only z-[70] bg-primary px-4 py-3 text-on-primary focus:not-sr-only focus:fixed focus:start-4 focus:top-2"
      >{{ $t("navbar.skip_to_content") }}</a
    >
    <NavbarTop
      class="flex-shrink-0"
      :command-open="isCommandOpen"
      @open-command="isCommandOpen = true"
    />

    <div
      class="relative flex min-h-0 flex-1 flex-col overflow-hidden md:flex-row"
    >
      <nav
        :aria-label="$t('navbar.workspace_navigation')"
        class="ui-studio-rail"
      >
        <NuxtLink
          v-for="workspace in workspaces"
          :key="workspace.path"
          :to="workspace.path"
          :aria-label="$t(`navbar.workspace_links.${workspace.label}`)"
          :aria-current="isActive(workspace.path) ? 'location' : undefined"
          class="cds--side-nav__link"
          :class="{ 'cds--side-nav__link--current': isActive(workspace.path) }"
          :title="$t(`navbar.workspace_links.${workspace.label}`)"
        >
          <ChartBarIcon
            v-if="workspace.label === 'analytics'"
            class="size-4 text-shell-text"
            aria-hidden="true"
          />
          <span
            v-else
            class="ui-studio-icon"
            :data-workspace="workspace.label"
            aria-hidden="true"
          />
          <span class="cds--side-nav__link-text">{{
            $t(`navbar.workspace_links.${workspace.label}`)
          }}</span>
        </NuxtLink>
      </nav>
      <div class="relative flex min-h-0 min-w-0 flex-1 overflow-hidden">
        <main
          id="studio-main"
          tabindex="-1"
          class="relative min-h-0 min-w-0 flex-1 overflow-auto overscroll-contain bg-canvas"
        >
          <slot />
        </main>
        <LazyAiChatDrawer />
      </div>
    </div>

    <UtilsCommandBar />
    <UploadTransfers />
    <AdministrationPasskeySetup />
  </div>
</template>

<style>
html,
body,
#__nuxt {
  height: 100%;
  min-height: 0;
  margin: 0;
}
body {
  overflow: hidden;
  overscroll-behavior: none;
}
</style>

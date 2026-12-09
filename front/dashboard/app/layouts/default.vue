<script setup lang="ts">
import {
  BookOpenIcon,
  CircleStackIcon,
  RectangleGroupIcon,
  Squares2X2Icon,
} from "@heroicons/vue/24/outline";

const route = useRoute();
const workspaces = [
  { path: "/pengolo/library", label: "library", icon: BookOpenIcon },
  { path: "/ontology", label: "registry", icon: CircleStackIcon },
  { path: "/pipeline", label: "pipeline", icon: RectangleGroupIcon },
  { path: "/builder", label: "builder", icon: Squares2X2Icon },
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
        class="flex shrink-0 overflow-x-auto border-t border-shell-text/20 bg-shell md:flex-col md:py-2"
      >
        <NuxtLink
          v-for="workspace in workspaces"
          :key="workspace.path"
          :to="workspace.path"
          :aria-label="$t(`navbar.workspace_links.${workspace.label}`)"
          :aria-current="isActive(workspace.path) ? 'location' : undefined"
          class="flex min-h-12 shrink-0 items-center gap-2 border-s-4 border-transparent px-3 text-ui text-shell-text hover:bg-shell-hover focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-shell-focus"
          :class="
            isActive(workspace.path)
              ? '!border-primary !bg-shell-hover font-semibold'
              : undefined
          "
          :title="$t(`navbar.workspace_links.${workspace.label}`)"
        >
          <component :is="workspace.icon" class="size-5" aria-hidden="true" />
          <span class="md:sr-only">{{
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

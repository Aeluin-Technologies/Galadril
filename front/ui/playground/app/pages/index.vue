<script setup lang="ts">
import { ref } from "vue";
import {
  ArrowPathIcon,
  Squares2X2Icon,
  CircleStackIcon,
  ChartBarIcon,
  QuestionMarkCircleIcon,
  PlusIcon,
} from "@heroicons/vue/24/outline";

const navigation = [
  { href: "#workspace", label: "Overview", icon: Squares2X2Icon },
  { href: "#data-sources", label: "Data sources", icon: CircleStackIcon },
  { href: "/charts", label: "Chart gallery", icon: ChartBarIcon },
];
const view = ref<{
  create: () => void;
  synchronize: () => Promise<void>;
} | null>(null);
const notice = ref("");
const route = useRoute();
const showWebComponent = computed(
  () => route.query.theme === "carbon" || route.query.theme === "galadril",
);
const webComponentReady = ref(false);
watch(
  showWebComponent,
  async (preview) => {
    if (!preview || !import.meta.client || webComponentReady.value) return;
    await import("@carbon/web-components/es/components/button/button.js");
    webComponentReady.value = true;
  },
  { immediate: true },
);
</script>

<template>
  <div
    class="min-h-screen bg-canvas font-sans text-ui text-foreground antialiased"
  >
    <a
      href="#workspace"
      class="sr-only rounded-control bg-primary px-4 py-3 text-on-primary focus:not-sr-only focus:fixed focus:start-4 focus:top-4 focus:z-toast"
      >Skip to content</a
    >
    <UiShellHeader>
      <NuxtLink
        to="/"
        aria-label="Galadril Studio home"
        class="flex items-center px-4 font-semibold focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-shell-focus"
      >
        Galadril
        <span class="ms-2 border-s border-shell-text/30 ps-2 font-normal"
          >Studio</span
        >
      </NuxtLink>
      <template #actions>
        <UiIconButton
          :icon="QuestionMarkCircleIcon"
          label="About this demonstration"
          class="!size-12 !text-shell-text enabled:hover:!bg-shell-hover focus-visible:!outline-shell-focus focus-visible:!-outline-offset-2"
          @click="
            notice =
              'This workspace uses local demonstration data. No production source is modified.'
          "
        />
      </template>
    </UiShellHeader>
    <div class="min-w-0 md:flex md:min-h-[calc(100vh-var(--ui-shell-height))]">
      <nav
        aria-label="Workspace navigation"
        class="flex min-w-0 overflow-x-auto border-t border-shell-text/20 bg-shell md:w-12 md:shrink-0 md:flex-col md:pt-2"
      >
        <NuxtLink
          v-for="item in navigation"
          :key="item.href"
          :to="item.href"
          :title="item.label"
          class="flex min-h-10 shrink-0 items-center gap-3 border-s-4 border-transparent px-3 text-shell-text hover:bg-shell-hover focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-shell-focus"
          :aria-current="
            item.href === (route.hash || '#workspace') ? 'location' : undefined
          "
          :class="
            item.href === (route.hash || '#workspace')
              ? '!border-primary !bg-shell-hover font-semibold'
              : undefined
          "
        >
          <component
            :is="item.icon"
            class="size-4 shrink-0"
            aria-hidden="true"
          />
          <span class="md:sr-only">{{ item.label }}</span>
        </NuxtLink>
      </nav>
      <main
        id="workspace"
        tabindex="-1"
        class="min-w-0 flex-1 space-y-6 p-4 focus:outline-none sm:p-6 lg:p-8"
      >
        <UiPageHeader
          title="Operations overview"
          eyebrow="Operations"
          description="Monitor source health and manage connections."
        >
          <template #actions
            ><UiButton
              variant="secondary"
              tooltip="Open the source connection form"
              @click="view?.create()"
              ><template #leading><PlusIcon aria-hidden="true" /></template>Add
              a source</UiButton
            >
            <UiButton
              :action="() => view?.synchronize()"
              tooltip="Refresh all source statuses and check their connections"
              ><template #leading><ArrowPathIcon aria-hidden="true" /></template
              >Synchronize sources</UiButton
            ></template
          >
        </UiPageHeader>
        <UiAlert v-if="notice" title="About this workspace">{{
          notice
        }}</UiAlert>
        <WorkspaceView ref="view" />
        <component
          :is="'cds-button'"
          v-if="showWebComponent && webComponentReady"
          href="/charts"
          link-role="link"
          kind="primary"
          size="md"
        >
          Open chart gallery
        </component>
      </main>
    </div>
  </div>
</template>

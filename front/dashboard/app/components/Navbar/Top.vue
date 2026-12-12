<script setup lang="ts">
import { ChevronRightIcon, SparklesIcon } from "@heroicons/vue/24/outline";
import { useAiChatStore } from "~/stores/useAiChat";

defineProps<{ commandOpen: boolean }>();
const emit = defineEmits<{ "open-command": [] }>();

const route = useRoute();
const { t, te } = useI18n();
const chatStore = useAiChatStore();

interface Breadcrumb {
  label: string;
  path: string;
  isLast: boolean;
}

const breadcrumbs = computed<Breadcrumb[]>(() => {
  const pathNodes = route.path.split("/").filter((node) => node !== "");
  return pathNodes.map((node, index) => {
    const path =
      node === "settings"
        ? "/settings/sso"
        : "/" + pathNodes.slice(0, index + 1).join("/");
    const i18nKey =
      node === "marketplace"
        ? "navbar.workspace_links.marketplace"
        : `routes.${node}`;
    const label =
      node === "settings"
        ? "Administration"
        : node === "sso"
          ? "Organization"
          : te(i18nKey)
            ? t(i18nKey)
            : node
                .replace(/-/g, " ")
                .replace(/\b\w/g, (char) => char.toUpperCase());

    return { label, path, isLast: index === pathNodes.length - 1 };
  });
});
</script>

<template>
  <UiShellHeader class="relative z-[60]">
    <nav
      class="flex min-w-0 items-center gap-1"
      :aria-label="$t('navbar.location')"
    >
      <NuxtLink
        :aria-label="$t('navbar.brand')"
        to="/"
        class="flex h-full shrink-0 items-center gap-2 px-4 hover:bg-shell-hover focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-shell-focus"
      >
        <span class="studio-navbar__app-icon" aria-hidden="true" />
        <span class="hidden whitespace-nowrap font-semibold sm:inline">{{
          $t("navbar.brand")
        }}</span>
      </NuxtLink>

      <template v-for="crumb in breadcrumbs" :key="crumb.path">
        <ChevronRightIcon
          class="hidden size-3.5 shrink-0 text-shell-text/60 md:block"
        />
        <NuxtLink
          v-if="!crumb.isLast || crumb.path === '/pipeline'"
          :to="crumb.path"
          class="hidden truncate px-2 py-1.5 text-shell-text/90 hover:bg-shell-hover focus-visible:outline focus-visible:outline-2 focus-visible:outline-shell-focus md:inline"
          >{{ crumb.label }}</NuxtLink
        >
        <span
          v-else
          class="hidden truncate px-2 py-1.5 text-shell-text/80 md:inline"
          >{{ crumb.label }}</span
        >
      </template>
    </nav>

    <template #actions>
      <div class="studio-navbar__actions">
        <UiButton
          data-tour="copilot"
          variant="ghost"
          selection-tone="neutral"
          :aria-pressed="chatStore.isChatOpen"
          :aria-controls="chatStore.isChatOpen ? 'pengolo-drawer' : undefined"
          :aria-label="$t('navbar.pengolo')"
          class="studio-navbar__pengolo"
          @click="chatStore.toggleChat"
        >
          <SparklesIcon aria-hidden="true" />
          <span class="hidden sm:inline">{{ $t("navbar.pengolo") }}</span>
        </UiButton>
        <NavbarAccount />
      </div>
    </template>
    <template #center>
      <UiSearchTrigger
        data-tour="search"
        :label="$t('navbar.search.placeholder')"
        :prompt="$t('navbar.search.prompt')"
        :shortcut="$t('navbar.search.shortcut')"
        :open="commandOpen"
        aria-keyshortcuts="Control+K Meta+K"
        @click="emit('open-command')"
      />
    </template>
  </UiShellHeader>
</template>

<style scoped>
.studio-navbar__app-icon {
  flex: none;
  inline-size: 1rem;
  block-size: 1rem;
  mask: var(--ui-apps-icon) center / contain no-repeat;
  background: currentColor;
}

.studio-navbar__actions {
  display: flex;
  align-items: center;
  gap: var(--ui-space-05);
  padding-inline-end: var(--ui-space-05);
}

.studio-navbar__actions :deep(.studio-navbar__pengolo) {
  min-block-size: var(--ui-shell-height);
  color: var(--cds-text-primary);
}

.studio-navbar__actions
  :deep(.studio-navbar__pengolo:focus:not(:focus-visible)) {
  border-color: transparent;
  box-shadow: none;
}

.studio-navbar__actions :deep(.studio-navbar__pengolo:hover) {
  color: var(--cds-text-primary);
}

.studio-navbar__actions
  :deep(.studio-navbar__pengolo[aria-pressed="true"]::after) {
  position: absolute;
  inset: auto 0 0;
  block-size: 2px;
  background: var(--cds-border-interactive);
  content: "";
}

.studio-navbar__actions
  :deep(.studio-navbar__pengolo[aria-pressed="true"] > svg) {
  color: var(--cds-link-primary);
}
</style>

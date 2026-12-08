<script setup lang="ts">
import {
  XMarkIcon,
  ArrowTopRightOnSquareIcon,
  SparklesIcon,
} from "@heroicons/vue/24/outline";
import { usePengoloUi } from "~/stores/usePengoloUi";
import { usePengoloChats } from "~/stores/usePengoloChats";
const ui = usePengoloUi();
const chats = usePengoloChats();
async function close() {
  await ui.closeTemporary();
  ui.drawerOpen = false;
}
async function expand() {
  ui.drawerOpen = false;
  await navigateTo(
    chats.active && !ui.temporary ? `/pengolo/${chats.active.id}` : "/pengolo",
  );
}
</script>
<template>
  <Teleport to="body">
    <Transition name="pengolo-drawer"
      ><aside
        v-if="ui.drawerOpen"
        id="pengolo-drawer"
        class="p-drawer"
        aria-label="Pengolo assistant"
      >
        <header class="p-drawer-header">
          <span><SparklesIcon />Pengolo</span>
          <div>
            <UiIconButton
              variant="ghost"
              type="button"
              :icon="ArrowTopRightOnSquareIcon"
              label="Open Pengolo workspace"
              @click="expand"
            /><UiIconButton
              variant="ghost"
              type="button"
              :icon="XMarkIcon"
              label="Close Pengolo assistant"
              @click="close"
            />
          </div>
        </header>
        <AiWorkspace compact view="chat" /></aside
    ></Transition>
  </Teleport>
</template>
<style scoped>
.p-drawer {
  position: fixed;
  right: 20px;
  bottom: 20px;
  width: min(480px, calc(100vw - 24px));
  height: min(720px, calc(100dvh - 90px));
  display: flex;
  flex-direction: column;
  border: 1px solid var(--cds-border-subtle-01);
  overflow: hidden;
  background: var(--cds-layer-01);
  box-shadow: var(--ui-shadow-popover);
  z-index: 55;
}
.p-drawer-header {
  height: var(--ui-shell-height);
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-inline: var(--ui-space-05);
  border-block-end: 1px solid var(--cds-border-subtle-01);
  color: var(--cds-text-primary);
}
.p-drawer-header > span,
.p-drawer-header > div {
  display: flex;
  align-items: center;
  gap: var(--ui-space-03);
}
.p-drawer-header svg {
  width: 16px;
  height: 16px;
}
.p-drawer .p-workspace {
  flex: 1;
  min-height: 0;
}
.pengolo-drawer-enter-active,
.pengolo-drawer-leave-active {
  transition: opacity var(--ui-duration) var(--ui-ease-productive);
}
.pengolo-drawer-enter-from,
.pengolo-drawer-leave-to {
  opacity: 0;
}
@media (prefers-reduced-motion: reduce) {
  .pengolo-drawer-enter-active,
  .pengolo-drawer-leave-active {
    transition: none;
  }
}
@media (max-width: 600px) {
  .p-drawer {
    right: 8px;
    bottom: 8px;
    width: calc(100vw - 16px);
    height: calc(100dvh - 80px);
  }
}
</style>

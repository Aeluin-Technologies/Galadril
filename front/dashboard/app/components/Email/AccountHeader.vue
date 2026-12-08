<script setup lang="ts">
import {
  ArrowLeftIcon,
  ArrowPathIcon,
  EllipsisHorizontalIcon,
  PencilSquareIcon,
  ShieldCheckIcon,
  EyeIcon,
  TrashIcon,
} from "@heroicons/vue/24/outline";
import type { MenuItem } from "@galadril/ui/types";
import {
  can,
  emailAccountActions,
  type EmailAccount,
  type EmailAccountAction,
} from "~/utils/email";
const props = defineProps<{
  account: EmailAccount;
  busy: boolean;
}>();
const emit = defineEmits<{ action: [action: EmailAccountAction | "sync"] }>();
const route = useRoute();
const { t } = useI18n();
const actions = computed<MenuItem[]>(() => {
  const labels = {
    test: t("email.test"),
    edit: t("email.editCredentials"),
    servers: t("email.editServers"),
    collection: t("email.editCollection"),
    access: t("email.manageAccess"),
    reveal: t("email.reveal"),
    delete: t("email.delete"),
  };
  const icons = {
    test: ShieldCheckIcon,
    edit: PencilSquareIcon,
    servers: PencilSquareIcon,
    collection: PencilSquareIcon,
    access: ShieldCheckIcon,
    reveal: EyeIcon,
    delete: TrashIcon,
  };
  return emailAccountActions(props.account.rights).map((id) => ({
    id,
    label: labels[id],
    icon: icons[id],
    tone: id === "delete" ? "danger" : "default",
  }));
});
function selectAction(id: string) {
  const action = emailAccountActions(props.account.rights).find(
    (action) => action === id,
  );
  if (action) emit("action", action);
}
</script>

<template>
  <UiNavigationLink class="w-fit">
    <NuxtLink
      :to="{
        path: route.path,
        hash: '#email',
        query: { ...route.query, account: undefined, view: undefined },
      }"
    >
      <ArrowLeftIcon aria-hidden="true" />{{ $t("email.allAccounts") }}
    </NuxtLink>
  </UiNavigationLink>
  <UiCard
    :title="account.config.name"
    :description="
      account.config.name !== account.config.address
        ? account.config.address
        : undefined
    "
  >
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-2">
        <UiBadge
          :tone="
            account.sync_status === 'ok'
              ? 'success'
              : account.sync_status === 'needs_attention'
                ? 'warning'
                : 'neutral'
          "
          >{{
            $t(
              account.config.imap_host
                ? `email.sync.${account.sync_status}`
                : "email.noIncomingServer",
            )
          }}</UiBadge
        >
        <UiBadge v-if="!account.config.enabled" tone="warning">{{
          $t("email.disabled")
        }}</UiBadge>
      </div>
      <div class="flex items-center gap-2">
        <UiButton
          v-if="
            can(account, 'use') &&
            account.config.enabled &&
            account.config.imap_host
          "
          variant="secondary"
          :loading="busy"
          @click="$emit('action', 'sync')"
          ><ArrowPathIcon aria-hidden="true" />{{
            $t("email.syncNow")
          }}</UiButton
        >
        <UiMenu
          v-if="actions.length"
          :label="$t('email.accountActions')"
          :items="actions"
          :trigger-icon="EllipsisHorizontalIcon"
          icon-only
          variant="ghost"
          :disabled="busy"
          @select="selectAction"
        />
      </div>
    </div>
  </UiCard>
</template>

<script setup lang="ts">
import type { EmailAccount, EmailConfig, EmailEndpoint } from "~/utils/email";
import { connectionUpdate, validMailHost } from "~/utils/email";

const props = defineProps<{
  account: EmailAccount;
  mode: "identity" | "servers" | "collection";
}>();
const identity = computed(() => props.mode === "identity");
const servers = computed(() => props.mode === "servers");
const collection = computed(
  () => props.mode === "collection" && !!config.value.imap_host,
);
const serversChanged = computed(
  () => config.value.imap_host !== props.account.config.imap_host,
);
const credentialsNeeded = computed(
  () => identity.value || serversChanged.value,
);
const open = defineModel<boolean>("open", { default: false });
const emit = defineEmits<{ saved: [] }>();
const { t } = useI18n();
const api = useEmailApi();
const copyConfig = (): EmailConfig => ({
  ...props.account.config,
  folders: [...props.account.config.folders],
});
const config = ref<EmailConfig>(copyConfig());
const username = ref(""),
  password = ref(""),
  folders = ref("INBOX");
const poll = ref("120");
function applyDiscovery(imap: EmailEndpoint) {
  if (!loading.value) config.value.imap_host = imap.host;
}
const loading = ref(false),
  error = ref("");
function clear() {
  username.value = "";
  password.value = "";
  error.value = "";
}
watch(
  open,
  (value) => {
    clear();
    if (value) {
      config.value = copyConfig();
      folders.value = config.value.folders.join(", ");
      poll.value = String(config.value.poll_seconds);
    }
  },
  { immediate: true },
);
onDeactivated(() => {
  clear();
  open.value = false;
});
onBeforeUnmount(clear);
async function save() {
  if (loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    if (servers.value && !validMailHost(config.value.imap_host))
      throw new Error("servers");
    if (serversChanged.value && (!username.value || !password.value))
      throw new Error("credentials");
    config.value.folders = folders.value
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    config.value.poll_seconds = Number(poll.value);
    config.value.imap_host = config.value.imap_host.trim();
    if (!config.value.imap_host) config.value.ingest = false;
    await api.operation(
      connectionUpdate(
        { ...props.account, config: config.value },
        username.value,
        password.value,
      ),
    );
    clear();
    open.value = false;
    emit("saved");
  } catch {
    error.value = t("email.saveError");
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <UiDialog
    v-model:open="open"
    :title="
      mode === 'servers'
        ? $t('email.editServers')
        : mode === 'collection'
          ? $t('email.editCollection')
          : $t('email.editCredentials')
    "
    :description="$t('email.credentialsPrivate')"
    :dismissible="!loading"
    :close-label="$t('actions.close')"
  >
    <form
      id="email-connection"
      class="grid gap-4 sm:grid-cols-2"
      @submit.prevent="save"
    >
      <UiAlert v-if="error" tone="danger" class="sm:col-span-2">{{
        error
      }}</UiAlert>
      <EmailDiscovery
        v-if="open && servers"
        :initial-domain="account.config.address.split('@').pop() ?? ''"
        :disabled="loading"
        @apply="applyDiscovery"
      />
      <UiInput
        v-if="identity"
        v-model="config.name"
        :label="$t('email.connectionName')"
        required
        maxlength="128"
      />
      <UiInput
        v-if="identity"
        v-model="config.address"
        readonly
        type="email"
        :label="$t('email.address')"
        required
        autocomplete="off"
      />
      <UiInput
        v-if="servers"
        v-model="config.imap_host"
        :label="$t('email.imapServer')"
        autocomplete="off"
        required
      />
      <UiInput
        v-if="collection"
        v-model="folders"
        :label="$t('email.folders')"
        :help="$t('email.foldersHelp')"
        required
      />
      <UiSelect
        v-if="collection"
        v-model="config.initial_sync"
        :label="$t('email.initialSync')"
        :help="$t('email.initialSyncHelp')"
        :options="[
          { value: 'new', label: $t('email.newOnly') },
          { value: 'all', label: $t('email.allHistory') },
        ]"
      />
      <UiInput
        v-if="collection"
        v-model="poll"
        type="number"
        min="60"
        max="86400"
        :label="$t('email.pollSeconds')"
        required
      />
      <UiInput
        v-if="credentialsNeeded"
        v-model="username"
        :label="$t('email.replacementUsername')"
        autocomplete="off"
        :required="serversChanged"
      />
      <UiInput
        v-if="credentialsNeeded"
        v-model="password"
        type="password"
        :label="$t('email.replacementPassword')"
        autocomplete="new-password"
        :required="serversChanged"
      />
      <UiAlert v-if="credentialsNeeded" tone="info" class="sm:col-span-2">{{
        $t("email.rotationHelp")
      }}</UiAlert>
      <UiCheckbox
        v-if="collection"
        v-model="config.enabled"
        :label="$t('email.enabled')"
      />
      <UiCheckbox
        v-if="collection"
        v-model="config.ingest"
        :label="$t('email.ingest')"
        :help="$t('email.ingestHelp')"
      />
    </form>
    <template #footer
      ><UiButton
        variant="secondary"
        :disabled="loading"
        @click="open = false"
        >{{ $t("actions.cancel") }}</UiButton
      ><UiButton
        type="submit"
        form="email-connection"
        :loading="loading"
        :pending-label="$t('email.saving')"
        >{{ $t("email.saveConnection") }}</UiButton
      ></template
    >
  </UiDialog>
</template>

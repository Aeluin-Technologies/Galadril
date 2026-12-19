<script setup lang="ts">
import { modelApi } from "~/services/models";
import { protocols, type ProviderConnection } from "~/utils/model-profile";

const props = defineProps<{
  platform: boolean;
  connections: ProviderConnection[];
  busy: boolean;
}>();
const emit = defineEmits<{
  create: [item: ProviderConnection];
  probe: [id: string];
}>();
const { t } = useI18n();
const blank = () => ({
  id: "",
  provider: "",
  endpoint: "",
  protocol: "openai_chat",
  auth: "bearer",
});
const draft = reactive(blank());
const selected = ref("");
const current = computed(() =>
  props.connections.find((c) => c.id === selected.value),
);
const options = (items: string[]) =>
  items.map((value) => ({ label: value, value }));
const discovery = shallowRef<{
  connection: string;
  models: Awaited<ReturnType<typeof modelApi.discover>>;
}>();
const secret = ref("");
const expiry = ref("");
const revision = ref<number>();
const pending = ref(false);
const confirm = ref(false);
const status = ref("");
let controller: AbortController | undefined;
const clear = () => {
  controller?.abort();
  discovery.value = undefined;
  controller = undefined;
  secret.value = "";
  expiry.value = "";
  pending.value = false;
  confirm.value = false;
  revision.value = undefined;
  status.value = "";
};
watch([current, () => props.platform], clear, { flush: "sync" });
onBeforeUnmount(clear);
onDeactivated(clear);
const discover = async (id: string) => {
  if (props.busy || pending.value) return;
  selected.value = "";
  clear();
  const request = new AbortController();
  controller = request;
  pending.value = true;
  try {
    const models = await modelApi.discover(props.platform, id, request.signal);
    if (!request.signal.aborted) discovery.value = { connection: id, models };
  } catch {
    if (!request.signal.aborted) status.value = "failed";
  } finally {
    if (controller === request) {
      controller = undefined;
      pending.value = false;
    }
  }
};
const create = () => {
  if (props.connections.some((c) => c.id === draft.id)) {
    status.value = "duplicate";
    return;
  }
  selected.value = draft.id;
  emit("create", { ...draft, credential: crypto.randomUUID() });
};
const credential = async (operation: "read" | "write" | "revoke") => {
  const item = current.value;
  if (
    !item ||
    pending.value ||
    props.busy ||
    (operation === "write" && !secret.value) ||
    (operation === "revoke" && (!confirm.value || !revision.value))
  )
    return;
  pending.value = true;
  status.value = "";
  confirm.value = false;
  const request = new AbortController();
  controller = request;
  try {
    const command =
      operation === "read"
        ? {}
        : operation === "revoke"
          ? { expected_revision: revision.value }
          : {
              secret:
                item.auth === "mtls"
                  ? secret.value.replaceAll("\\n", "\n")
                  : secret.value,
              expected_revision: revision.value,
              expires_at:
                !revision.value && expiry.value
                  ? Math.floor(Date.parse(expiry.value) / 1000)
                  : undefined,
            };
    const result = modelApi.credential(
      props.platform,
      item,
      request.signal,
      command,
    );
    secret.value = "";
    const next = await result;
    if (request.signal.aborted) return;
    revision.value = operation === "revoke" ? undefined : next;
    status.value = operation === "revoke" ? "revoked" : "credentialReady";
  } catch {
    if (!request.signal.aborted) {
      status.value = "failed";
      revision.value = undefined;
    }
  } finally {
    if (controller === request) {
      controller = undefined;
      pending.value = false;
    }
  }
};
</script>
<template>
  <div class="space-y-5">
    <UiCard :title="t('models.connections')">
      <div
        v-for="item in connections"
        :key="item.id"
        class="flex flex-wrap items-center gap-3 border-b border-border py-3"
      >
        <div class="min-w-0 flex-1">
          <strong>{{ item.id }} · {{ item.provider }}</strong>
          <p class="break-all text-sm text-muted">
            {{ item.protocol }} · {{ item.endpoint }}
          </p>
        </div>
        <UiButton
          variant="secondary"
          :disabled="busy || pending"
          @click="emit('probe', item.id)"
          >{{ t("models.probe") }}</UiButton
        >
        <UiButton
          variant="ghost"
          :disabled="busy || pending"
          @click="selected = item.id"
          >{{ t("models.credentials") }}</UiButton
        >
        <UiButton
          variant="ghost"
          :disabled="busy || pending"
          @click="discover(item.id)"
          >{{ t("models.discover") }}</UiButton
        >
      </div>
      <section v-if="discovery" class="space-y-2 py-4" aria-live="polite">
        <h3 class="font-semibold">{{ discovery.connection }}</h3>
        <p>{{ t("models.reported") }}</p>
        <p v-if="!discovery.models.length">{{ t("models.noModels") }}</p>
        <div
          v-for="model in discovery.models"
          :key="model.id"
          class="flex flex-wrap gap-3 break-all"
        >
          <strong>{{ model.id }}</strong>
          <span>{{ model.capabilities.join(", ") || "—" }}</span>
          <span v-if="model.context"
            >{{ t("models.context") }} {{ model.context }}</span
          >
        </div>
      </section>
      <p v-if="!connections.length" class="text-muted">
        {{ t("models.noConnections") }}
      </p>
      <UiAlert
        v-if="status"
        :tone="
          status === 'failed' || status === 'duplicate' ? 'danger' : 'success'
        "
        >{{ t(`models.${status}`) }}</UiAlert
      >
      <form
        v-if="current"
        autocomplete="off"
        class="mt-5 space-y-3"
        @submit.prevent="credential('write')"
      >
        <h3 class="font-semibold">
          {{ current.id }} · {{ t("models.credentials") }}
        </h3>
        <p>{{ t("models.credentialHelp") }}</p>
        <UiButton
          variant="secondary"
          :disabled="pending || busy"
          @click="credential('read')"
          >{{ t("models.readRevision") }}</UiButton
        >
        <p v-if="revision">{{ t("models.revision", { revision }) }}</p>
        <UiInput
          v-model="secret"
          :label="t('models.secret')"
          :help="t(`models.auth.${current.auth}`)"
          required
          type="password"
          maxlength="16384"
          autocomplete="new-password"
          :disabled="pending || busy"
        />
        <UiInput
          v-if="!revision"
          v-model="expiry"
          type="datetime-local"
          :label="t('models.expires')"
          :disabled="pending || busy"
        />
        <div class="flex flex-wrap items-center gap-3">
          <UiButton
            type="submit"
            :loading="pending"
            :disabled="busy || !secret"
            >{{ t(revision ? "models.rotate" : "models.enroll") }}</UiButton
          >
          <UiCheckbox
            v-if="revision"
            v-model="confirm"
            :label="t('models.confirm')"
            :disabled="busy || pending"
          />
          <UiButton
            v-if="revision"
            variant="danger"
            :disabled="!confirm || busy || pending"
            @click="credential('revoke')"
            >{{ t("models.revoke") }}</UiButton
          >
          <UiButton variant="ghost" @click="selected = ''">{{
            t("models.close")
          }}</UiButton>
        </div>
      </form>
    </UiCard>
    <UiCard
      as="form"
      :title="t('models.newConnection')"
      @submit.prevent="create"
    >
      <div class="grid gap-4 md:grid-cols-2">
        <UiInput
          v-model="draft.id"
          :label="t('models.id')"
          required
          maxlength="128"
        />
        <UiInput
          v-model="draft.provider"
          :label="t('models.provider')"
          required
          maxlength="128"
        />
        <UiSelect
          v-model="draft.protocol"
          :label="t('models.protocol')"
          :options="options(protocols)"
        />
        <UiSelect
          v-model="draft.auth"
          :label="t('models.authentication')"
          :options="options(['bearer', 'api_key', 'basic', 'mtls'])"
        />
        <UiInput
          v-model="draft.endpoint"
          class="md:col-span-2"
          :label="t('models.endpoint')"
          type="url"
          required
          pattern="https://.+"
          maxlength="1024"
        />
      </div>
      <UiButton
        class="mt-4"
        type="submit"
        :loading="busy"
        :disabled="pending"
        >{{ t("models.addConnection") }}</UiButton
      >
    </UiCard>
  </div>
</template>

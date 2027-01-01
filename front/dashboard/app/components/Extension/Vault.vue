<script setup lang="ts">
import type { ExtensionRelease, VaultSlot } from "~/utils/extension-ui";
import { parseVaultReceipt, type VaultReceipt } from "~/utils/plugin-instances";
const props = defineProps<{
  release: ExtensionRelease;
  workspaceId: string;
  resourceId: string;
  slots: VaultSlot[];
  label?: string;
  toggle?: boolean;
}>();
const { t } = useI18n();
const selected = ref(props.slots[0]?.slot ?? "");
const slot = computed(() =>
  props.slots.find((item) => item.slot === selected.value),
);
const choices = computed(() =>
  props.slots.map(({ slot, kind }) => ({
    value: slot,
    label: slot + " · " + kind,
  })),
);
const value = ref("");
const flag = ref(false);
const pair = ref(false);
const username = ref("");
const eraseInput = () => {
  username.value = "";
  value.value = "";
};
watch(pair, eraseInput, { flush: "sync" });
const handle = shallowRef<VaultReceipt>();
const erasing = ref(false);
const revoked = ref(false);
const pending = defineModel<boolean>("pending", { default: false });
const failed = ref(false);
let controller: AbortController | undefined;
const clear = () => {
  controller?.abort();
  controller = undefined;
  eraseInput();
  flag.value = false;
  pair.value = false;
  handle.value = undefined;
  revoked.value = false;
  failed.value = false;
  pending.value = false;
  erasing.value = false;
};
watch(
  [
    selected,
    () => props.release,
    () => props.workspaceId,
    () => props.resourceId,
  ],
  clear,
  { flush: "sync" },
);
onBeforeUnmount(clear);
onDeactivated(clear);

type Operation = "create" | "recover" | "update" | "rotate" | "revoke";
const allowed = (action: Operation) =>
  slot.value?.purposes.includes(action === "recover" ? "create" : action) &&
  !revoked.value;
const save = computed(() => (handle.value ? "update" : "create"));
/** Only the first-party endpoint receives the value. No plugin action can read this form. */
const perform = async (operation: Operation) => {
  if (
    pending.value ||
    !allowed(operation) ||
    !slot.value ||
    (operation === "revoke" && !erasing.value)
  )
    return;
  const previous =
    operation === "create" || operation === "recover"
      ? undefined
      : handle.value;
  const request = new AbortController();
  controller = request;
  pending.value = true;
  failed.value = false;
  erasing.value = false;
  try {
    const body = JSON.stringify({
      capability_id: props.release.capabilityId,
      version: props.release.version,
      installation_id: props.release.revision,
      workspace_id: props.workspaceId,
      resource_id: props.resourceId,
      slot: selected.value,
      command: {
        operation,
        ...previous,
        ...(operation === "create" || operation === "update"
          ? {
              value: props.toggle
                ? String(flag.value)
                : pair.value && slot.value.kind === "credential"
                  ? JSON.stringify({
                      username: username.value,
                      password: value.value,
                    })
                  : value.value,
            }
          : {}),
      },
    });
    eraseInput();
    const response = await fetch("/plugin-vault/v1", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      mode: "same-origin",
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(30000)]),
      body,
    });
    if (!response.ok) throw new Error("Vault request denied");
    const result: unknown = await response.json();
    if (request.signal.aborted) return;
    handle.value = parseVaultReceipt(result, previous);
    revoked.value = operation === "revoke";
  } catch {
    if (request.signal.aborted) return;
    handle.value = undefined;
    failed.value = true;
  } finally {
    if (controller === request) {
      pending.value = false;
      controller = undefined;
    }
  }
};
</script>
<template>
  <form
    class="studio-extension-credential"
    autocomplete="off"
    @submit.prevent="perform(save)"
  >
    <UiSelect
      v-if="!label"
      v-model="selected"
      :options="choices"
      :label="t('instances.slot')"
      :disabled="pending"
    />
    <p v-if="slot" class="studio-extension-description">
      {{ t("instances.retention", { days: slot.retentionDays }) }}
    </p>
    <UiAlert v-if="failed" tone="danger">{{
      t("instances.vaultError")
    }}</UiAlert>
    <UiAlert v-if="handle" tone="success"
      >{{
        t(revoked ? "instances.revoked" : "instances.handle", {
          revision: handle.revision,
        })
      }}
      <bdi class="studio-extension-identity">{{
        handle.reference
      }}</bdi></UiAlert
    >
    <template v-if="slot?.kind === 'credential' && allowed(save)">
      <UiCheckbox
        v-model="pair"
        :label="t('instances.pair')"
        :disabled="pending"
      />
      <UiInput
        v-if="pair"
        v-model="username"
        autocomplete="off"
        maxlength="320"
        :label="t('instances.username')"
        required
        :disabled="pending"
      />
    </template>
    <UiCheckbox
      v-if="allowed(save) && toggle"
      v-model="flag"
      :label="label ?? t('instances.private')"
      :disabled="pending"
    />
    <UiInput
      v-else-if="allowed(save)"
      v-model="value"
      autocomplete="new-password"
      type="password"
      maxlength="16384"
      :label="label ?? t('instances.private')"
      required
      :disabled="pending"
    />
    <div class="studio-extension-actions">
      <UiButton
        v-if="allowed(save)"
        type="submit"
        :loading="pending"
        :disabled="(!toggle && !value) || (pair && !username)"
        >{{ t(handle ? "instances.replace" : "instances.store") }}</UiButton
      >
      <UiButton
        v-if="allowed('recover')"
        variant="secondary"
        :disabled="pending"
        @click="perform('recover')"
        >{{ t("instances.recover") }}</UiButton
      >
      <UiButton
        v-if="handle && allowed('rotate')"
        variant="secondary"
        :disabled="pending"
        @click="perform('rotate')"
        >{{ t("instances.rotate") }}</UiButton
      >
      <UiButton
        v-if="handle && allowed('revoke')"
        variant="danger"
        :disabled="pending"
        @click="erasing ? perform('revoke') : (erasing = true)"
        >{{
          t(erasing ? "instances.confirmRevoke" : "instances.revoke")
        }}</UiButton
      >
      <UiButton v-if="erasing" variant="ghost" @click="erasing = false">{{
        t("actions.cancel")
      }}</UiButton>
    </div>
  </form>
</template>

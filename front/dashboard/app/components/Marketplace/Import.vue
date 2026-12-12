<script setup lang="ts">
import { record } from "../../../shared/records.ts";
import {
  parsePluginArchiveReceipt,
  type PluginArchiveReceipt,
} from "~/utils/plugin-archive";

const emit = defineEmits<{ submitted: [] }>();

const open = ref(false);
const input = ref<HTMLInputElement>();
const file = shallowRef<File>();
const busy = ref(false);
const failure = ref<"invalidArchive" | "importFailed">();
const receipt = shallowRef<PluginArchiveReceipt>();
let request: AbortController | undefined;

const reset = () => {
  request?.abort();
  request = undefined;
  busy.value = false;
  open.value = false;
  file.value = undefined;
  failure.value = undefined;
  receipt.value = undefined;
};
onBeforeUnmount(reset);
onDeactivated(reset);
const select = () => {
  const selected = input.value?.files?.item(0);
  if (input.value) input.value.value = "";
  file.value = undefined;
  failure.value = undefined;
  if (!selected) return;
  if (
    !/\.zip$/i.test(selected.name) ||
    selected.size < 4 ||
    selected.size > 512 * 1024
  ) {
    failure.value = "invalidArchive";
    return;
  }
  file.value = selected;
};

/** The browser transports opaque bytes. Only Registry parses the package. */
const submit = async () => {
  if (!file.value || busy.value) return;
  const controller = new AbortController();
  request = controller;
  busy.value = true;
  failure.value = undefined;
  try {
    const bytes = new Uint8Array(await file.value.arrayBuffer());
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    const sha256 = Array.from(digest, (byte) =>
      byte.toString(16).padStart(2, "0"),
    ).join("");
    if (controller.signal.aborted) return;
    if (
      bytes[0] !== 80 ||
      bytes[1] !== 75 ||
      bytes[2] !== 3 ||
      bytes[3] !== 4
    ) {
      failure.value = "invalidArchive";
      return;
    }
    let binary = "";
    for (let offset = 0; offset < bytes.length; offset += 8192)
      binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
    const response = await $fetch<unknown>("/graphql", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      retry: 0,
      timeout: 30000,
      signal: controller.signal,
      body: {
        query:
          "mutation ImportPlugin($archive:String!){importPluginArchive(archive:$archive)}",
        variables: { archive: btoa(binary) },
      },
    });
    if (controller.signal.aborted) return;
    const envelope = record(response);
    const payload = record(envelope.data).importPluginArchive;
    const result = parsePluginArchiveReceipt(
      typeof payload === "string" ? JSON.parse(payload) : payload,
    );
    if (
      (Array.isArray(envelope.errors) && envelope.errors.length > 0) ||
      result?.sha256 !== sha256
    )
      throw new Error("Unverified archive receipt");
    receipt.value = result;
    emit("submitted");
  } catch {
    if (!controller.signal.aborted) failure.value = "importFailed";
  } finally {
    if (request === controller) {
      file.value = undefined;
      busy.value = false;
      request = undefined;
    }
  }
};
</script>
<template>
  <UiButton @click="open = true">{{ $t("marketplace.importPlugin") }}</UiButton>
  <UiDialog
    v-if="open"
    :close-label="$t('marketplace.close')"
    :open="open"
    class="studio-extension-surface"
    :title="$t('marketplace.importPlugin')"
    @close="reset"
  >
    <div class="marketplace-consent">
      <p>{{ $t("marketplace.quarantine") }}</p>
      <template v-if="receipt">
        <UiAlert tone="success">{{ $t("marketplace.submitted") }}</UiAlert>
        <p>{{ receipt.pluginId }} · {{ receipt.version }}</p>
        <code class="ui-archive-receipt">{{ receipt.sha256 }}</code>
      </template>
      <template v-else>
        <div class="cds--file">
          <p class="cds--file--label">{{ $t("marketplace.archive") }}</p>
          <p class="cds--label-description">
            {{ $t("marketplace.archiveHint") }}
          </p>
          <input
            ref="input"
            type="file"
            class="cds--file-input"
            tabindex="-1"
            accept=".zip,application/zip"
            :aria-label="$t('marketplace.archive')"
            :disabled="busy"
            @change="select"
          />
          <UiButton
            variant="secondary"
            :disabled="busy"
            @click="input?.click()"
            >{{ $t("marketplace.chooseArchive") }}</UiButton
          >
        </div>
        <p v-if="file" class="marketplace-break">
          <bdi>{{ file.name }}</bdi>
        </p>
        <UiAlert v-if="failure" tone="danger">{{
          $t("marketplace." + failure)
        }}</UiAlert>
      </template>
    </div>
    <template v-if="!receipt" #footer>
      <UiButton variant="secondary" :disabled="busy" @click="reset">
        {{ $t("actions.cancel") }}
      </UiButton>
      <UiButton :loading="busy" :disabled="!file || busy" @click="submit">{{
        $t("marketplace.submitArchive")
      }}</UiButton>
    </template>
  </UiDialog>
</template>

<script setup lang="ts">
import type { ExtensionEntry, ExtensionRelease } from "~/utils/extension-ui";
import {
  consentBinding,
  consentClients,
  providerAuthorization,
  type ConsentClient,
} from "~/utils/extension-consent";

const props = defineProps<{
  release: ExtensionRelease;
  entry: ExtensionEntry;
}>();
const emit = defineEmits<{ connected: [] }>();
const { t } = useI18n();
const { session } = useAccount();
const route = useRoute();
const router = useRouter();
const { capabilityId, version, revision } = props.release;
const clients = consentClients(
  useRuntimeConfig().public.extensionConsent,
  capabilityId,
  version,
  props.entry.route ?? "",
);
const api = useExtensionApi(capabilityId, version, revision);
const available = shallowRef<ConsentClient[]>([]);
const address = ref("");
const failed = ref(false);
const busy = ref(false);
const pending = "studio.extension.consent.v1";
let disposed = false;
function binding(state: string) {
  const account = session.value;
  if (!account || disposed) throw new Error("Missing session");
  return consentBinding([
    account.tenant,
    account.subject,
    capabilityId,
    version,
    revision,
    props.entry.id,
    state,
  ]);
}
async function start(client: ConsentClient) {
  if (busy.value || !address.value.trim()) return;
  failed.value = false;
  busy.value = true;
  const login = address.value.trim();
  try {
    const result = await api.operation({
      operation: "consent_begin",
      provider: client.provider,
      address: login,
    });
    const destination = providerAuthorization(
      client,
      location.origin,
      login,
      result,
    );
    const digest = await binding(destination.searchParams.get("state") ?? "");
    if (disposed) return;
    sessionStorage.setItem(pending, digest);
    location.assign(destination.href);
  } catch {
    failed.value = true;
  } finally {
    busy.value = false;
  }
}
onMounted(async () => {
  try {
    const { state, code, error } = route.query;
    if (state !== undefined || code !== undefined || error !== undefined) {
      await router.replace({
        path: "/marketplace",
        query: {
          view: "installations",
          plugin: capabilityId,
          version,
          configure: props.entry.id,
        },
      });
      const previous = sessionStorage.getItem(pending);
      sessionStorage.removeItem(pending);
      if (
        !clients.length ||
        error !== undefined ||
        typeof state !== "string" ||
        typeof code !== "string" ||
        !code ||
        code.length > 4096 ||
        previous !== (await binding(state)) ||
        disposed
      )
        throw new Error("Invalid consent return");
      await api.operation({ operation: "consent_complete", code, state });
      if (!disposed) emit("connected");
    }
    if (!clients.length || disposed) return;
    const providers = await api.operation({ operation: "consent_providers" });
    if (!disposed && Array.isArray(providers))
      available.value = clients.filter((client) =>
        providers.includes(client.provider),
      );
  } catch {
    failed.value = true;
  }
});
onBeforeUnmount(() => {
  disposed = true;
  address.value = "";
  api.cancel();
});
</script>
<template>
  <UiAlert v-if="failed" tone="danger">{{
    t("extensionHost.consentError")
  }}</UiAlert>
  <UiCard v-if="available.length">
    <div class="studio-extension-stack">
      <h2 class="ui-heading-section">
        {{ t("extensionHost.authorize", { name: capabilityId }) }}
      </h2>
      <UiInput
        v-model="address"
        type="email"
        :label="t('extensionHost.account')"
        autocomplete="off"
      />
      <div class="studio-extension-actions">
        <UiButton
          v-for="client in available"
          :key="client.provider"
          :disabled="busy || !address"
          @click="start(client)"
        >
          {{
            t("extensionHost.continue", {
              name: client.provider === "google" ? "Google" : "Microsoft",
            })
          }}
        </UiButton>
      </div>
    </div>
  </UiCard>
</template>

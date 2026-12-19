<script setup lang="ts">
import Connections from "~/components/Models/Connections.vue";
import Deployments from "~/components/Models/Deployments.vue";
import Bindings from "~/components/Models/Bindings.vue";
import SettingsNavigation from "~/components/Settings/Navigation.vue";
import { capabilities, type ProviderConnection } from "~/utils/model-profile";

definePageMeta({ middleware: ["administrator"] });
const { t } = useI18n();
useHead({ title: () => t("models.title") });
const route = useRoute();
const platform = computed(() => route.query.scope === "platform");
const base = computed(() =>
  platform.value ? "/settings/models?scope=platform" : "/settings/models",
);
const sections = computed(() =>
  (platform.value
    ? ["bindings", "connections", "deployments"]
    : ["bindings", "connections", "deployments", "usage"]
  ).map((id) => ({
    id,
    label: t(`models.${id}`),
    description: t(`models.${id}Help`),
  })),
);
const active = computed(
  () => sections.value.find((s) => "#" + s.id === route.hash)?.id ?? "bindings",
);
const {
  view,
  busy,
  status,
  save,
  reload,
  resolve,
  resolution,
  usage,
  loadUsage,
  probe,
} = useModelProfile(platform);
const capability = ref("generation");
const slot = ref("");
const add = (item: ProviderConnection) => {
  const profile = view.value?.profile;
  if (profile)
    void save({ ...profile, connections: [...profile.connections, item] });
};
watch([capability, slot], () => {
  resolution.value = undefined;
});
watch([platform, active], () => {
  slot.value = "";
  resolution.value = undefined;
});
</script>
<template>
  <section
    class="h-full min-h-0 overflow-y-auto bg-canvas"
    :aria-label="t('models.title')"
  >
    <div class="mx-auto max-w-6xl space-y-6 px-5 py-8 sm:px-8 lg:py-10">
      <NuxtLink class="text-sm text-accent" to="/settings/sso">{{
        t("administration.copy.administration")
      }}</NuxtLink>
      <header class="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 class="text-2xl font-semibold text-foreground">
            {{ t("models.title") }}
          </h1>
          <p class="mt-2 text-muted">
            {{ t(platform ? "models.platformIntro" : "models.intro") }}
          </p>
        </div>
        <UiNavigationLink variant="section"
          ><NuxtLink
            :to="
              platform ? '/settings/models' : '/settings/models?scope=platform'
            "
            >{{ t(platform ? "models.tenant" : "models.platform") }}</NuxtLink
          ></UiNavigationLink
        >
      </header>
      <div class="flex flex-col gap-8 lg:flex-row lg:gap-12">
        <SettingsNavigation
          :label="t('models.title')"
          :sections="sections"
          :active="active"
          :base="base"
        />
        <div class="min-w-0 flex-1 space-y-5" :aria-busy="busy">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="min-w-0">
              <strong>{{
                t(platform ? "models.platform" : "models.tenant")
              }}</strong>
              <p
                v-if="view?.revision"
                class="break-all font-mono text-xs text-muted"
              >
                {{ t("models.revision", { revision: view.revision }) }}
              </p>
            </div>
            <UiButton variant="secondary" :disabled="busy" @click="reload">{{
              t("models.reload")
            }}</UiButton>
          </div>
          <UiAlert
            v-if="status"
            :tone="status === 'failed' ? 'danger' : 'success'"
            >{{ t(`models.${status}`) }}</UiAlert
          >
          <template v-if="view">
            <Connections
              v-if="active === 'connections'"
              :platform="platform"
              :connections="view.profile.connections"
              :busy="busy"
              @create="add"
              @probe="probe"
            />
            <Deployments
              v-else-if="active === 'deployments'"
              :platform="platform"
              :profile="view.profile"
              :busy="busy"
              @save="save"
            />
            <Bindings
              v-else-if="active === 'bindings'"
              :platform="platform"
              :profile="view.profile"
              :busy="busy"
              @save="save"
            />
            <template v-else-if="!platform">
              <UiCard
                as="form"
                :title="t('models.resolve')"
                @submit.prevent="resolve(capability, slot)"
              >
                <div class="grid gap-4 md:grid-cols-2">
                  <UiSelect
                    v-model="capability"
                    :disabled="busy"
                    :label="t('models.capability')"
                    :options="
                      capabilities.map((value) => ({ value, label: value }))
                    "
                  />
                  <UiInput
                    v-model="slot"
                    :label="t('models.slot')"
                    required
                    maxlength="128"
                    :disabled="busy"
                  />
                </div>
                <UiButton type="submit" class="mt-4" :loading="busy">{{
                  t("models.resolve")
                }}</UiButton>
                <div v-if="resolution" class="mt-4" role="status">
                  <strong
                    >{{ resolution.provider }} · {{ resolution.model }} ·
                    {{ resolution.revision }}</strong
                  >
                  <p>{{ t(`models.origins.${resolution.origin}`) }}</p>
                  <p v-if="resolution.remote" class="text-sm text-muted">
                    {{ t("models.unverified") }}
                  </p>
                </div>
              </UiCard>
              <UiCard
                :title="t('models.usage')"
                :description="t('models.period')"
              >
                <UiButton
                  variant="secondary"
                  :loading="busy"
                  @click="loadUsage"
                  >{{ t("models.loadUsage") }}</UiButton
                >
                <p v-if="usage?.length === 0">{{ t("models.noUsage") }}</p>
                <div
                  v-for="row in usage"
                  :key="JSON.stringify(row)"
                  class="space-y-1 border-b border-border py-4"
                >
                  <strong
                    >{{ row.provider }} · {{ row.model }} ·
                    {{ row.capability }}</strong
                  >
                  <p>{{ t(`models.origins.${row.origin}`) }}</p>
                  <p class="text-sm text-muted">
                    {{
                      t("models.metrics", {
                        requests: row.requests,
                        errors: row.errors,
                        tokens: row.tokens ?? "—",
                        latency: row.latency.toFixed(1),
                        cost: row.cost ?? "—",
                        currency: row.currency ?? "",
                      })
                    }}
                  </p>
                </div>
              </UiCard>
            </template>
          </template>
        </div>
      </div>
    </div>
  </section>
</template>

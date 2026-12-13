<script setup lang="ts">
import type { MarketplaceRelease } from "~/utils/marketplace";
const props = defineProps<{
  release: MarketplaceRelease;
  pending: boolean;
}>();
const emit = defineEmits<{
  close: [];
  confirm: [parameters: undefined, resume: boolean];
}>();
const approved = ref(false);
const recovery = ref("");
const recoverable = computed(
  () => props.release.state === "disabled" && !!props.release.installationId,
);
const enable = computed(() => props.release.state !== "active");
</script>

<template>
  <UiDialog
    :close-label="$t('marketplace.close')"
    class="studio-extension-surface"
    :open="true"
    :title="
      $t(
        enable ? 'marketplace.confirmInstall' : 'marketplace.confirmDeactivate',
      )
    "
    :dismissible="!pending"
    @update:open="
      (open) => {
        if (!open) emit('close');
      }
    "
  >
    <div class="marketplace-consent">
      <div class="marketplace-consent__identity">
        <p class="marketplace-label marketplace-break">
          {{ release.marketplace.name }} · {{ release.version }}
        </p>
        <p class="marketplace-secondary marketplace-break">
          {{ release.marketplace.publisher }}
        </p>
      </div>
      <template v-if="enable">
        <p>{{ $t("marketplace.confirmDescription") }}</p>
        <dl class="cds--tile marketplace-consent__scope">
          <div>
            <dt class="marketplace-label">
              {{ $t("marketplace.capability") }}
            </dt>
            <dd class="marketplace-secondary marketplace-break">
              {{ release.capabilityId }}
            </dd>
          </div>
          <div>
            <dt class="marketplace-label">
              {{ $t("marketplace.permissions") }}
            </dt>
            <dd
              v-if="!release.marketplace.permissions?.length"
              class="marketplace-secondary"
            >
              {{ $t("marketplace.notDeclared") }}
            </dd>
            <dd v-else>
              <ul class="marketplace-list marketplace-secondary">
                <li
                  v-for="(item, index) in release.marketplace.permissions"
                  :key="index"
                >
                  {{ item }}
                </li>
              </ul>
            </dd>
          </div>
          <div>
            <dt class="marketplace-label">
              {{ $t("marketplace.dataCategories") }}
            </dt>
            <dd
              v-if="!release.marketplace.dataCategories?.length"
              class="marketplace-secondary"
            >
              {{ $t("marketplace.notDeclared") }}
            </dd>
            <dd v-else>
              <ul class="marketplace-list marketplace-secondary">
                <li
                  v-for="(item, index) in release.marketplace.dataCategories"
                  :key="index"
                >
                  {{ item }}
                </li>
              </ul>
            </dd>
          </div>
          <div>
            <dt class="marketplace-label">
              {{ $t("marketplace.destinations") }}
            </dt>
            <dd
              v-if="!release.marketplace.destinations?.length"
              class="marketplace-secondary"
            >
              {{ $t("marketplace.notDeclared") }}
            </dd>
            <dd v-else>
              <ul class="marketplace-list marketplace-secondary">
                <li
                  v-for="(item, index) in release.marketplace.destinations"
                  :key="index"
                >
                  {{ item }}
                </li>
              </ul>
            </dd>
          </div>
        </dl>
        <MarketplaceRecovery
          v-if="recoverable"
          v-model="recovery"
          :pending="pending"
        />
        <UiCheckbox
          v-model="approved"
          :label="$t('marketplace.approve')"
          :disabled="pending"
        />
      </template>
      <p v-else>{{ $t("marketplace.deactivateDescription") }}</p>
    </div>
    <template #footer>
      <UiButton variant="secondary" :disabled="pending" @click="emit('close')">
        {{ $t("actions.cancel") }}
      </UiButton>
      <UiButton
        :variant="enable ? 'primary' : 'danger'"
        :disabled="enable && (!approved || (recoverable && !recovery))"
        :loading="pending"
        @click="emit('confirm', undefined, recovery === 'resume')"
        >{{
          $t(enable ? "marketplace.activate" : "marketplace.deactivate")
        }}</UiButton
      >
    </template>
  </UiDialog>
</template>

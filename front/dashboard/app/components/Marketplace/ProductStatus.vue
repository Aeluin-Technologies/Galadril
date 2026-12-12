<script setup lang="ts">
import type { MarketplaceRelease } from "~/utils/marketplace";

const props = defineProps<{
  release: MarketplaceRelease;
  configuration?: boolean;
}>();
const tone = computed(() => {
  switch (props.release.state) {
    case "active":
      return "success";
    case "unapproved":
      return "warning";
    default:
      return "neutral";
  }
});
</script>

<template>
  <div class="marketplace-status">
    <UiBadge :tone="tone">{{
      $t(`marketplace.state.${release.state}`)
    }}</UiBadge>
    <UiBadge
      v-if="
        configuration &&
        release.state === 'active' &&
        release.marketplace.configurationRequired
      "
      tone="warning"
      >{{ $t("marketplace.configurationRequired") }}</UiBadge
    >
  </div>
</template>

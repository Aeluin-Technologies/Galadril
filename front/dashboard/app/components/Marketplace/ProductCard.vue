<script setup lang="ts">
import type { MarketplaceRelease } from "~/utils/marketplace";

defineProps<{ release: MarketplaceRelease; installations: boolean }>();
</script>

<template>
  <article class="cds--tile marketplace-card">
    <div class="marketplace-card__status">
      <MarketplaceProductIcon :icon="release.marketplace.icon" />
      <MarketplaceProductStatus :release="release" />
    </div>
    <header class="marketplace-card__heading">
      <h3 class="marketplace-card__title">
        <NuxtLink
          :to="{
            path: '/marketplace',
            query: {
              ...(installations ? { view: 'installations' } : {}),
              plugin: release.capabilityId,
              version: release.version,
            },
          }"
          :prefetch="false"
          class="cds--link marketplace-card__link"
          >{{ release.marketplace.name }}</NuxtLink
        >
      </h3>
      <p class="marketplace-card__publisher">
        {{ release.marketplace.publisher }}
      </p>
    </header>
    <p class="marketplace-card__description">
      {{ release.marketplace.description }}
    </p>
    <footer class="marketplace-card__footer">
      <span class="marketplace-card__category">{{
        release.marketplace.category ||
        $t(`marketplace.origin.${release.marketplace.origin}`)
      }}</span>
      <span class="marketplace-card__version">
        <span>{{ release.version }}</span>
        <span
          class="marketplace-icon marketplace-icon--next"
          aria-hidden="true"
        />
      </span>
    </footer>
  </article>
</template>

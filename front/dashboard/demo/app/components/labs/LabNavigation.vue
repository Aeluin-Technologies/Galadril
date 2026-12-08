<script setup lang="ts">
const route = useRoute();
const sections = [
  { href: "/analyze/labs/causal", label: "Causal Lab" },
  { href: "/analyze/labs/scenarios", label: "Scenario Lab" },
  { href: "/analyze/labs/optimization", label: "Optimization Studio" },
];
</script>

<template>
  <nav class="cds--tabs demo-view-tabs" aria-label="Labs">
    <ul class="cds--tabs__nav cds--tab--list">
      <li
        v-for="section in sections"
        :key="section.href"
        class="cds--tabs__nav-item"
        :class="{
          'cds--tabs__nav-item--selected': route.path === section.href,
        }"
      >
        <NuxtLink :to="section.href" class="cds--tabs__nav-link">
          {{ section.label }}
        </NuxtLink>
      </li>
    </ul>
  </nav>
</template>

<script setup lang="ts">
import { company } from "~/data/company";
import { dashboards } from "../../../components/analytics/dashboard-definitions";

const filter = ref("");
const catalog = computed(() => {
  const match = filter.value.trim().toLowerCase();
  return dashboards.filter(({ title, domain, description }) =>
    `${title} ${domain} ${description}`.toLowerCase().includes(match),
  );
});
</script>

<template>
  <div class="grid min-w-0 gap-6">
    <UiPageHeader
      title="Dashboards"
      eyebrow="Analyze / Catalog"
      :description="`Review, assemble and compare dashboards for ${company.name}.`"
    >
      <template #actions>
        <NuxtLink
          class="text-primary-foreground underline"
          to="/analyze/analytics"
          >Open shared analysis</NuxtLink
        >
      </template>
    </UiPageHeader>
    <section
      class="grid gap-3 border-y border-border bg-surface p-4"
      aria-label="Dashboard catalog filters"
    >
      <UiSearch
        v-model="filter"
        label="Find a dashboard"
        placeholder="Search title, domain or description"
        class="max-w-md"
      />
      <p class="text-ui-meta text-muted" role="status">
        {{ catalog.length }} dashboards
      </p>
    </section>
    <UiEmptyState
      v-if="!catalog.length"
      title="No dashboards found"
      description="Change your search to see other dashboards."
    />
    <div v-else class="grid gap-4 md:grid-cols-3">
      <UiCard
        v-for="dashboard in catalog"
        :key="dashboard.id"
        :title="dashboard.title"
        :description="dashboard.description"
        class="h-full"
      >
        <p class="text-ui text-muted">
          {{ dashboard.domain }} · {{ dashboard.widgets.length }} widgets
        </p>
        <template #footer>
          <NuxtLink
            class="flex items-center justify-between gap-4 text-primary-foreground underline"
            :to="`/analyze/dashboards/${dashboard.id}`"
            :aria-label="dashboard.title"
          >
            Open dashboard <span aria-hidden="true">→</span>
          </NuxtLink>
        </template>
      </UiCard>
    </div>
  </div>
</template>

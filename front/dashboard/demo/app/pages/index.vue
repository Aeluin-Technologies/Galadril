<script setup lang="ts">
import { company } from "~/data/company";
import { workspaces } from "~/data/navigation";
</script>

<template>
  <div class="demo-landing">
    <section class="demo-intro">
      <UiPageHeader
        :title="company.name"
        description="Review a connected supply chain scenario across the Galadril Studio workspaces."
      />
      <ul class="demo-entry-points" aria-label="Featured paths">
        <li>
          <NuxtLink to="/build/registry"
            >Review the Registry <span aria-hidden="true">→</span></NuxtLink
          >
        </li>
        <li>
          <NuxtLink to="/analyze/dashboards"
            >Open sales dashboards <span aria-hidden="true">→</span></NuxtLink
          >
        </li>
        <li>
          <NuxtLink to="/operate/runs"
            >Investigate an execution
            <span aria-hidden="true">→</span></NuxtLink
          >
        </li>
      </ul>
    </section>
    <section
      v-for="group in workspaces"
      :key="group.label"
      class="demo-workspace"
      :aria-labelledby="`workspace-${group.label.toLowerCase()}`"
    >
      <h2
        :id="`workspace-${group.label.toLowerCase()}`"
        class="ui-heading-section"
      >
        {{ group.label }}
      </h2>
      <div class="demo-tiles">
        <CarbonTileLink
          v-for="item in group.items"
          :key="item.to"
          :to="item.to"
          class="demo-tile"
        >
          <h3>{{ item.title }}</h3>
          <p>{{ item.description }}</p>
          <span class="demo-tile-arrow" aria-hidden="true"></span>
        </CarbonTileLink>
      </div>
    </section>
  </div>
</template>

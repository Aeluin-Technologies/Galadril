<script setup lang="ts">
import type { PluginArchiveReceipt } from "~/utils/plugin-archive";

defineProps<{ archives: readonly PluginArchiveReceipt[] }>();
const heading = useId();
</script>

<template>
  <section class="marketplace-pending" :aria-labelledby="heading">
    <h2 :id="heading" class="ui-heading-section">
      {{ $t("marketplace.pendingArchives") }}
    </h2>
    <p class="marketplace-secondary">
      {{ $t("marketplace.pendingArchivesDescription") }}
    </p>
    <div class="marketplace-table-scroll">
      <table
        class="cds--data-table cds--data-table--sm"
        :aria-labelledby="heading"
      >
        <thead>
          <tr>
            <th scope="col">{{ $t("marketplace.plugin") }}</th>
            <th scope="col">{{ $t("marketplace.version") }}</th>
            <th scope="col">{{ $t("marketplace.archiveDigest") }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="archive in archives" :key="archive.sha256">
            <th scope="row" class="marketplace-break">
              {{ archive.pluginId }}
            </th>
            <td class="marketplace-break">{{ archive.version }}</td>
            <td class="marketplace-break">
              <code class="ui-archive-receipt">{{ archive.sha256 }}</code>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

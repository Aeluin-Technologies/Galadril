<script setup lang="ts">
import type { EmailProposal } from "~/types/pengolo-activity";

defineProps<{ proposal: EmailProposal }>();
</script>

<template>
  <UiCard :title="proposal.subject" class="my-4">
    <dl class="mb-3 space-y-2 break-words text-sm">
      <div>
        <dt class="font-medium">{{ $t("pengolo.archivedDraft.to") }}</dt>
        <dd>{{ proposal.to.join(", ") }}</dd>
      </div>
      <div v-if="proposal.cc.length">
        <dt class="font-medium">{{ $t("pengolo.archivedDraft.cc") }}</dt>
        <dd>{{ proposal.cc.join(", ") }}</dd>
      </div>
      <div v-if="proposal.bcc.length">
        <dt class="font-medium">{{ $t("pengolo.archivedDraft.bcc") }}</dt>
        <dd>{{ proposal.bcc.join(", ") }}</dd>
      </div>
    </dl>
    <p class="whitespace-pre-wrap break-words text-sm leading-6">
      {{ proposal.body }}
    </p>
  </UiCard>
</template>

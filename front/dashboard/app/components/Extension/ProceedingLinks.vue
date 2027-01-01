<script setup lang="ts">
import type { BusinessContext, ExtensionRelease } from "~/utils/extension-ui";
import type { InstanceRow } from "~/utils/plugin-instances";
import {
  decisionKinds,
  field,
  linkKinds,
  proceedingSession,
  type ProceedingSession,
} from "~/utils/proceeding-links";

const props = defineProps<{
  release: ExtensionRelease;
  context: BusinessContext;
  workspaceId: string;
  root: string;
  revision: number;
}>();
const { t } = useI18n();
const { session } = useAccount();
const { releases } = useNuxtApp().$extensionUi;
const links = shallowRef<Awaited<ReturnType<ProceedingSession["list"]>>>([]);
const results =
  shallowRef<Awaited<ReturnType<ProceedingSession["candidates"]>>>();
const files = shallowRef<{ id: string; items: InstanceRow[] }>();
const work = shallowRef<InstanceRow[]>([]);
const searchRows = shallowRef<
  Awaited<ReturnType<ProceedingSession["searchContext"]>>
>([]);
const number = ref("");
const choosing = ref("");
const startPage = ref("1");
const endPage = ref("1");
const choose = (id: string) => {
  choosing.value = id;
  startPage.value = "1";
  endPage.value = "1";
};
const kind = ref("connected_to");
const certainty = ref("medium");
const ground = ref("");
const order = ref("");
const selected = ref("");
const pending = ref(false);
const failed = ref(false);
const target = computed(() =>
  results.value?.out.find((x) => x.row.id === selected.value),
);
const options = (values: string[]) =>
  values.map((value) => ({ value, label: t("proceedings." + value) }));
const citation = (row: InstanceRow) =>
  [field(row, "number"), field(row, "date"), field(row, "kind")]
    .filter(Boolean)
    .join(" · ");
let request: AbortController | undefined;
const clear = () => {
  request?.abort();
  links.value = [];
  work.value = [];
  searchRows.value = [];
  results.value = undefined;
  files.value = undefined;
  choosing.value = "";
  ground.value = "";
  order.value = "";
  selected.value = "";
  pending.value = false;
};
const invalidate = () => {
  clear();
  number.value = "";
  failed.value = true;
};
onBeforeUnmount(() => {
  clear();
  window.removeEventListener("pengolo-access-invalidated", invalidate);
});
onDeactivated(invalidate);
watch([number, kind, selected], () => {
  order.value = "";
  ground.value = "";
});
watch(number, () => {
  results.value = undefined;
  selected.value = "";
});
const run = async (operation?: (api: ProceedingSession) => Promise<void>) => {
  if (pending.value) return;
  clear();
  const current = session.value;
  if (!current || !releases.value.includes(props.release)) return invalidate();
  failed.value = false;
  pending.value = true;
  request = new AbortController();
  const { signal } = request;
  const scope = {
    tenant: current.tenant,
    subject: current.subject,
    workspaceId: props.workspaceId,
    installationId: props.release.installationId,
    symbol: "Proceeding",
  };
  try {
    const api = proceedingSession(
      props.release,
      props.context,
      scope,
      signal,
      props.root,
      props.revision,
    );
    await api.check();
    await operation?.(api);
    const fresh = await api.list();
    await api.check();
    const visible = await api.working();
    if (!signal.aborted) {
      links.value = fresh;
      work.value = visible;
    }
  } catch {
    if (!signal.aborted) invalidate();
  } finally {
    if (!signal.aborted) pending.value = false;
  }
};
onMounted(() => {
  window.addEventListener("pengolo-access-invalidated", invalidate);
  void run();
});
const find = () => {
  const value = number.value.trim();
  if (value)
    void run(async (api) => {
      const found = await api.candidates(value);
      if (number.value.trim() === value) results.value = found;
    });
};
const propose = () => {
  const args = {
    target: selected.value,
    kind: kind.value,
    certainty: certainty.value,
    position: ground.value,
    order: order.value,
  };
  void run((api) =>
    api.propose(
      args.target,
      args.kind,
      args.certainty,
      args.position,
      args.order,
    ),
  );
};
const explore = (item: InstanceRow) =>
  run(async (api) => {
    searchRows.value = await api.searchContext(item);
  });
const inspect = (link: InstanceRow) =>
  run(async (api) => {
    files.value = { id: link.id, items: await api.documents(link) };
  });
</script>

<template>
  <section class="studio-extension-stack" :aria-label="t('proceedings.title')">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="ui-heading-section">{{ t("proceedings.title") }}</h3>
      <UiButton variant="ghost" :disabled="pending" @click="run()">{{
        t("proceedings.refresh")
      }}</UiButton>
    </div>
    <p class="studio-extension-description">{{ t("proceedings.boundary") }}</p>
    <UiAlert v-if="failed" tone="danger">{{
      t("instances.unavailable")
    }}</UiAlert>
    <p v-else-if="!pending && !links.length">{{ t("proceedings.empty") }}</p>
    <UiCard
      v-for="entry in links"
      :key="entry.link.id"
      :title="
        [field(entry.row, 'number'), entry.courts].filter(Boolean).join(' · ')
      "
    >
      <div class="studio-extension-stack">
        <div class="flex flex-wrap items-center gap-2">
          <UiBadge tone="info">{{
            t("proceedings." + field(entry.link, "kind"))
          }}</UiBadge>
          <span>{{ t("proceedings." + field(entry.link, "status")) }}</span>
          <span>{{ t("proceedings." + field(entry.link, "certainty")) }}</span>
          <span v-if="field(entry.row, 'status')">{{
            t("proceedings." + field(entry.row, "status"))
          }}</span>
        </div>
        <p>
          {{ t("proceedings." + field(entry.link, "origin")) }} ·
          {{ t("proceedings." + field(entry.link, "reason")) }} ·
          {{ t("proceedings.permitted") }}
        </p>
        <p v-for="review in entry.reviews" :key="review.id">
          {{ t("proceedings.joinder") }} ·
          {{ t("proceedings." + field(review, "status")) }}
        </p>
        <p v-for="(party, index) in entry.parties" :key="index">
          {{ party.name }} ·
          {{
            party.explicit ? party.quality : t("proceedings." + party.quality)
          }}
        </p>
        <p v-if="entry.ground">
          {{ t("proceedings.ground") }} · {{ entry.ground }}
        </p>
        <p v-for="item in entry.refs" :key="item.id">
          {{ t("proceedings." + field(item, "stage")) }}
          {{ field(item, "target_number") }} ·
          {{
            t("proceedings.pages", {
              first: field(item, "page_start"),
              last: field(item, "page_end"),
            })
          }}
        </p>
        <div class="flex flex-wrap gap-2">
          <template v-if="field(entry.link, 'status') === 'proposed'">
            <UiButton
              :disabled="pending"
              @click="run((api) => api.review(entry.link, 'confirmed'))"
              >{{ t("proceedings.confirm") }}</UiButton
            >
            <UiButton
              variant="ghost"
              :disabled="pending"
              @click="run((api) => api.review(entry.link, 'rejected'))"
              >{{ t("proceedings.reject") }}</UiButton
            >
          </template>
          <template v-else>
            <UiButton
              v-if="field(entry.link, 'kind') !== 'reference_only'"
              variant="secondary"
              :disabled="pending"
              @click="inspect(entry.link)"
              >{{ t("proceedings.inspect") }}</UiButton
            >
            <UiButton
              variant="ghost"
              :disabled="pending"
              @click="run((api) => api.review(entry.link, 'replaced'))"
              >{{ t("proceedings.remove") }}</UiButton
            >
          </template>
        </div>
        <template v-if="files?.id === entry.link.id">
          <p v-if="!files.items.length">{{ t("proceedings.noFiles") }}</p>
          <div
            v-for="item in files.items"
            :key="item.id"
            class="flex flex-wrap items-center gap-2"
          >
            <span
              >{{ field(item, "number") }} · {{ field(item, "title") }}</span
            >
            <UiButton
              variant="ghost"
              :disabled="pending"
              @click="run((api) => api.download(entry.link, item))"
              >{{ t("proceedings.open") }}</UiButton
            >
            <template
              v-if="
                [
                  'page_count',
                  'author',
                  'document_date',
                  'restrictions',
                  'fingerprint',
                ].every((k) => field(item, k))
              "
            >
              <UiButton
                v-if="choosing !== item.id"
                variant="secondary"
                :disabled="pending"
                @click="choose(item.id)"
                >{{ t("proceedings.choose") }}</UiButton
              >
              <form
                v-else
                class="flex flex-wrap gap-2 items-end"
                @submit.prevent="
                  run((api) => api.select(entry.link, item, startPage, endPage))
                "
              >
                <UiInput
                  v-model="startPage"
                  required
                  pattern="[1-9][0-9]*"
                  :label="t('proceedings.start')"
                />
                <UiInput
                  v-model="endPage"
                  required
                  pattern="[1-9][0-9]*"
                  :label="t('proceedings.end')"
                />
                <UiButton type="submit" :disabled="pending">{{
                  t("proceedings.select")
                }}</UiButton>
              </form>
            </template>
            <span v-else>{{ t("proceedings.incomplete") }}</span>
          </div>
        </template>
      </div>
    </UiCard>
    <form
      class="flex flex-wrap items-end gap-3"
      autocomplete="off"
      @submit.prevent="find"
    >
      <UiInput
        v-model="number"
        :label="t('proceedings.number')"
        :disabled="pending"
        required
      />
      <UiButton
        type="submit"
        variant="secondary"
        :disabled="!number.trim() || pending"
        >{{ t("proceedings.find") }}</UiButton
      >
    </form>
    <template v-if="results && !pending">
      <p v-if="!results.out.length">{{ t("proceedings.empty") }}</p>
      <template v-else>
        <UiSelect
          v-model="selected"
          :options="
            results.out.map((x) => ({
              value: x.row.id,
              label: [
                field(x.row, 'number'),
                x.courts,
                field(x.row, 'procedure'),
                field(x.row, 'opened_on'),
                x.parties.map((p) => p.name).join(', '),
              ]
                .filter(Boolean)
                .join(' · '),
            }))
          "
          :label="t('proceedings.target')"
        />
        <form
          v-if="target"
          class="flex flex-wrap items-end gap-3"
          @submit.prevent="propose"
        >
          <UiSelect
            v-model="kind"
            :label="t('proceedings.kind')"
            :options="options(linkKinds)"
          />
          <UiSelect
            v-model="certainty"
            :label="t('proceedings.certainty')"
            :options="options(['low', 'medium', 'high'])"
          />
          <UiSelect
            v-if="kind === 'evidentiary_dependency'"
            v-model="ground"
            :options="
              results.grounds.map((p) => ({
                value: p.id,
                label: field(p, 'grounds'),
              }))
            "
            :label="t('proceedings.ground')"
            required
          />
          <UiSelect
            v-if="decisionKinds.includes(kind)"
            v-model="order"
            :options="
              target.orders.map((d) => ({ value: d.id, label: citation(d) }))
            "
            :label="t('proceedings.decision')"
            required
          />
          <UiButton
            type="submit"
            :disabled="
              (kind === 'evidentiary_dependency' && !ground) ||
              (decisionKinds.includes(kind) && !order)
            "
            >{{ t("proceedings.propose") }}</UiButton
          >
        </form>
      </template>
    </template>
    <UiCard
      v-if="context.roots.includes('WorkDocument') && !failed && !pending"
      :title="t('proceedings.work')"
    >
      <div class="studio-extension-stack">
        <p class="studio-extension-description">
          {{ t("proceedings.private") }}
        </p>
        <p v-if="!work.length">{{ t("proceedings.noWork") }}</p>
        <div v-for="item in work" :key="item.id" class="studio-extension-stack">
          <div class="flex flex-wrap gap-2 items-center">
            <strong>{{ field(item, "title") }}</strong>
            <UiBadge tone="info">{{
              t("proceedings." + field(item, "stage"))
            }}</UiBadge>
            <span>{{ t("proceedings." + field(item, "purpose")) }}</span>
            <UiButton
              v-if="context.documents && item.documents.length"
              variant="ghost"
              @click="explore(item)"
              >{{ t("instances.search") }}</UiButton
            >
          </div>
          <ExtensionContextSearch
            v-if="searchRows[0]?.id === item.id"
            :linked="searchRows"
            :workspace-id="workspaceId"
            :release="release"
            documents
            @denied="invalidate"
          />
        </div>
      </div>
    </UiCard>
  </section>
</template>

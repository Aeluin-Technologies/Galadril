<script setup lang="ts">
import { defineComponent, h, type VNodeChild } from "vue";
import {
  parseMarketplaceMarkdown,
  type MarketplaceDocumentNode,
  type MarketplaceIllustration,
} from "~/utils/marketplace";

const props = defineProps<{
  readme?: string;
  illustrations?: readonly MarketplaceIllustration[];
}>();
const origin = useRequestURL().origin;
const content = computed(() =>
  parseMarketplaceMarkdown(props.readme ?? "", origin),
);
const illustrations = computed(
  () =>
    new Map((props.illustrations ?? []).map((image) => [image.sha256, image])),
);
const referenced = computed(() => {
  const values = new Set<string>();
  const collect = (nodes: readonly MarketplaceDocumentNode[]) => {
    for (const node of nodes) {
      if (node.kind === "illustration") values.add(node.sha256);
      else if ("children" in node) collect(node.children);
    }
  };
  collect(content.value);
  return values;
});
const gallery = computed(() =>
  (props.illustrations ?? []).filter(
    (image) => !referenced.value.has(image.sha256),
  ),
);
const staticClasses = new Map([
  ["table", "cds--data-table cds--data-table--sm"],
  ["ul", "cds--list--unordered"],
  ["ol", "cds--list--ordered"],
]);

/** Use a fixed node vocabulary and Vue text nodes for every untrusted string. */
const renderNode = (node: MarketplaceDocumentNode): VNodeChild => {
  switch (node.kind) {
    case "text":
      return node.text;
    case "br":
    case "hr":
      return h(node.kind);
    case "pre":
      return h(
        "pre",
        {
          class: "marketplace-document__code",
        },
        [h("code", node.text)],
      );
    case "code":
      return h(
        "code",
        { class: "marketplace-document__inline-code" },
        node.text,
      );
    case "link":
      return h(
        "a",
        {
          href: node.href,
          target: "_blank",
          rel: "noopener noreferrer",
          referrerpolicy: "no-referrer",
          class: "cds--link",
        },
        [
          ...node.children.map(renderNode),
          h(
            "span",
            { class: "marketplace-secondary" },
            ` (${node.hostname} ↗)`,
          ),
        ],
      );
    case "illustration": {
      const image = illustrations.value.get(node.sha256);
      return image
        ? h("img", {
            src: image.source,
            alt: image.alt,
            width: image.width,
            height: image.height,
            decoding: "async",
            class: "marketplace-illustration",
          })
        : node.alt;
    }
    default: {
      if (!("children" in node)) return null;
      const element = h(
        node.kind,
        { class: staticClasses.get(node.kind) },
        node.children.map(renderNode),
      );
      return node.kind === "table"
        ? h("div", { class: "marketplace-table-scroll" }, [element])
        : element;
    }
  }
};
const DocumentContent = defineComponent(
  () => () =>
    h("div", { class: "marketplace-document" }, content.value.map(renderNode)),
);
</script>

<template>
  <DocumentContent v-if="content.length" />
  <div v-if="gallery.length" class="marketplace-gallery">
    <img
      v-for="image in gallery"
      :key="image.sha256"
      :src="image.source"
      :alt="image.alt"
      :width="image.width"
      :height="image.height"
      decoding="async"
      class="marketplace-illustration"
    />
  </div>
</template>

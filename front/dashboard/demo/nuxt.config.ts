import { fileURLToPath } from "node:url";

export default defineNuxtConfig({
  compatibilityDate: "2025-07-15",
  ssr: false,
  devtools: { enabled: false },
  telemetry: false,
  nitro: { externals: { chmod: true } },
  modules: [
    fileURLToPath(new URL("../../ui/src/nuxt.ts", import.meta.url)),
    "@nuxtjs/i18n",
  ],
  i18n: {
    defaultLocale: "en",
    locales: ["en"],
    strategy: "no_prefix",
    detectBrowserLanguage: false,
    vueI18n: "./i18n.config.ts",
  },
  css: ["~/assets/demo.css"],
  tailwindcss: {
    config: {
      content: [
        fileURLToPath(new URL("./app/**/*.{vue,ts}", import.meta.url)),
        fileURLToPath(
          new URL(
            "../app/components/Pipeline/Editor{Canvas,Node}.vue",
            import.meta.url,
          ),
        ),
        fileURLToPath(
          new URL(
            "../app/components/Ontology/GolSourceEditor.vue",
            import.meta.url,
          ),
        ),
      ],
    },
  },
  app: {
    head: {
      htmlAttrs: { lang: "en", "data-ui-theme": "galadril" },
      title: "Galadril Studio Demo",
      meta: [{ name: "robots", content: "noindex, nofollow" }],
    },
  },
});

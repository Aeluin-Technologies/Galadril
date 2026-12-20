import { isDevelopment } from "std-env";
import { delimiter } from "node:path";
import { fileURLToPath } from "node:url";

const pdfSigningDependencies = [
  "@libpdf/core",
  "@peculiar/x509",
  "reflect-metadata",
];

export default defineNuxtConfig({
  $env: {
    "ui-test": {
      devtools: { enabled: false },
      vite: {
        server: {
          hmr: false,
          fs: {
            allow: [
              fileURLToPath(new URL("..", import.meta.url)),
              ...(process.env.GALADRIL_UI_TEST_SOURCE_ROOT
                ? [process.env.GALADRIL_UI_TEST_SOURCE_ROOT]
                : []),
              ...(process.env.GALADRIL_UI_TEST_FONT_ROOTS?.split(delimiter) ??
                []),
            ],
          },
        },
        optimizeDeps: {
          noDiscovery: true,
          include: [
            ...pdfSigningDependencies,
            "@opentelemetry/api",
            "@simplewebauthn/browser",
            "fuse.js",
            "@vue-flow/core",
            "@vue-flow/background",
            "@vue-flow/controls",
            "@galadril/ui > @floating-ui/dom",
            "@heroicons/vue/20/solid",
            "@galadril/ui > reka-ui",
            "yaml",
            "dompurify",
            "@traptitech/markdown-it-katex",
            "exceljs",
            "jszip",
            "highlight.js/lib/core",
            "highlight.js/lib/languages/bash",
            "highlight.js/lib/languages/css",
            "highlight.js/lib/languages/javascript",
            "highlight.js/lib/languages/json",
            "highlight.js/lib/languages/python",
            "highlight.js/lib/languages/rust",
            "highlight.js/lib/languages/sql",
            "highlight.js/lib/languages/typescript",
            "highlight.js/lib/languages/xml",
            "highlight.js/lib/languages/yaml",
            "markdown-it-footnote",
            "markdown-it",
          ],
        },
      },
      nitro: { externals: { chmod: true } },
    },
  },
  telemetry: false,
  runtimeConfig: { public: { extensionConsent: "", uploadStorageOrigin: "" } },
  css: [
    "katex/dist/katex.min.css",
    "highlight.js/styles/github.css",
    "~/assets/css/pengolo.css",
    "~/assets/css/administration.css",
  ],
  compatibilityDate: "2025-07-15",
  builder: "vite",
  vite: {
    plugins: [
      {
        name: "galadril:oxc-options",
        enforce: "post",
        config(config: unknown) {
          // Nuxt's legacy drop options are ignored whenever Oxc is configured.
          if (
            config &&
            typeof config === "object" &&
            "oxc" in config &&
            config.oxc &&
            "esbuild" in config &&
            config.esbuild
          )
            delete config.esbuild;
        },
      },
    ],
    environments: {
      ssr: {
        build: {
          // Nitro resolves shared sources from Vite's intermediate server bundle.
          rolldownOptions: { makeAbsoluteExternalsRelative: false },
        },
      },
    },
    optimizeDeps: {
      include: [
        ...pdfSigningDependencies,
        "grid-layout-plus",
        "vue-echarts",
        "@heroicons/vue/24/outline",
        "graphql-tag",
        "@vueuse/core",
      ],
    },
  },
  devtools: { enabled: isDevelopment },
  ssr: false,
  colorMode: { preference: "light", fallback: "light" },

  app: {
    keepalive: true,
    head: {
      htmlAttrs: { lang: "en", "data-ui-theme": "galadril" },
      charset: "utf-8",
      viewport: "width=device-width,initial-scale=1",
      title: "Galadril Dashboard",
      link: [
        { rel: "icon", type: "image/webp", href: "/favicon.webp" },
        { rel: "apple-touch-icon", href: "/favicon.webp" },
      ],
      meta: [
        {
          property: "apple-mobile-web-app-status-bar-style",
          content: "default",
        },
        { property: "og:type", content: "website" },
        { property: "og:site_name", content: "Galadril Dashboard" },
        { property: "og:title", content: "Galadril Dashboard" },
        {
          property: "og:description",
          content:
            "Galadril provides advanced data integration and AI platform for real-time complex systems.",
        },
        { property: "og:image", content: "/favicon.png" },
      ],
    },
  },

  sourcemap: {
    client: isDevelopment || Boolean(process.env.COVERAGE_DIR),
    server: isDevelopment,
  },
  devServer: {
    port: 3000,
  },

  modules: [
    "@pinia/nuxt",
    "@nuxtjs/apollo",
    "@nuxt/a11y",
    "@nuxt/eslint",
    "@nuxt/hints",
    "@nuxt/image",
    "@nuxtjs/color-mode",
    "@nuxtjs/i18n",
    "@galadril/ui/nuxt",
    "nuxt-echarts",
    ...(isDevelopment ? [] : ["nuxt-security"]),
  ],

  pinia: {
    storesDirs: ["./app/stores/**"],
  },

  apollo: {
    autoImports: true,
    clients: {
      default: "./apollo/default.ts",
    },
  },

  i18n: {
    defaultLocale: "en",
    vueI18n: "./i18n.config.ts",
    strategy: "no_prefix",
    langDir: ".",
    detectBrowserLanguage: {
      useCookie: true,
      cookieKey: "locale",
      redirectOn: "root",
      fallbackLocale: "en",
      alwaysRedirect: true,
    },
    locales: [
      {
        code: "en",
        iso: "en-US",
        file: "en-US.json",
        name: "English",
      },
      {
        code: "fr",
        language: "fr-FR",
        file: "fr-FR.json",
        name: "Français",
      },
    ],
    baseUrl: "",
  },

  echarts: {
    renderer: ["canvas", "svg"],
    charts: [
      "BarChart",
      "LineChart",
      "PieChart",
      "CandlestickChart",
      "GaugeChart",
      "GraphChart",
      "MapChart",
      "ScatterChart",
      "LinesChart",
    ],
    components: [
      "DatasetComponent",
      "GridComponent",
      "TooltipComponent",
      "LegendComponent",
      "GeoComponent",
    ],
  },

  routeRules: {
    "/login": {
      security: {
        headers: {
          permissionsPolicy: {
            "publickey-credentials-get": ["self"],
            "publickey-credentials-create": ["self"],
          },
        },
      },
    },
    "/auth/**": {
      security: {
        rateLimiter: {
          tokensPerInterval: 50,
          interval: 60000,
          ipHeader: "x-envoy-external-address",
          headers: true,
        },
        requestSizeLimiter: {
          maxRequestSizeInBytes: 8192,
          maxUploadFileRequestInBytes: 8192,
        },
      },
    },
  },

  nitro: {
    preset: "node-server",
    prerender: {
      autoSubfolderIndex: !isDevelopment,
    },
  },

  security: {
    sri: true,
    strict: true,
    hidePoweredBy: true,
    removeLoggers: true,
    headers: {
      crossOriginEmbedderPolicy: "credentialless",
      crossOriginOpenerPolicy: "same-origin",
      crossOriginResourcePolicy: "same-site",
      originAgentCluster: "?1",
      referrerPolicy: "same-origin",
      strictTransportSecurity: {
        maxAge: 63072000, // 2 years
        includeSubdomains: true,
        preload: true,
      },
      xFrameOptions: "DENY",
      contentSecurityPolicy: {
        "font-src": ["'self'", "data:"],
        "form-action": ["'self'"],
        "frame-ancestors": ["'none'"],
        "frame-src": ["'self'", "blob:"],
        "script-src": ["'self'", "'nonce-{{nonce}}'", "'strict-dynamic'"],
        "script-src-attr": ["'none'"],
        "object-src": ["'none'"],
        "base-uri": ["'self'"],
        "worker-src": ["'none'"],
        "connect-src": [
          "'self'",
          "https:",
          "wss:",
          "localhost:8080",
          "ws://localhost:8080",
        ],
        "img-src": ["'self'", "https:", "data:", "blob:"],
        "media-src": ["'self'", "https:"],
        "style-src": ["'self'", "'unsafe-inline'"],
        "upgrade-insecure-requests": false,
      },
      permissionsPolicy: {
        "publickey-credentials-get": ["self"],
        "publickey-credentials-create": ["self"],
        camera: [],
        geolocation: [],
        microphone: [],
        "sync-xhr": [],
      },
    },
    corsHandler: {
      methods: ["OPTIONS", "GET", "POST"],
      allowHeaders: ["Authorization", "Content-Type", "Accept"],
      credentials: false,
      maxAge: "86400",
      preflight: {
        statusCode: 200,
      },
    },
    allowedMethodsRestricter: {
      methods: ["OPTIONS", "GET", "POST"],
    },
    rateLimiter: false,
  },
});

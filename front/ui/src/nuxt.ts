import {
  addComponentsDir,
  createResolver,
  defineNuxtModule,
  installModule,
} from "@nuxt/kit";
import type { Nuxt } from "@nuxt/schema";
import type { ModuleHooks } from "@nuxtjs/tailwindcss";
import type { Config } from "tailwindcss";
import preset from "./tailwind";

declare module "@nuxt/schema" {
  interface NuxtHooks {
    "tailwindcss:config": ModuleHooks["tailwindcss:config"];
  }
}

export default defineNuxtModule({
  meta: {
    name: "@galadril/ui",
    configKey: "galadrilUi",
    compatibility: { nuxt: "^4.0.0" },
  },
  async setup(_options: Record<string, never>, nuxt: Nuxt) {
    const resolver = createResolver(import.meta.url);
    const resolve = (path: string) => resolver.resolve(path);
    const styles = [
      "@ibm/plex-sans/css/ibm-plex-sans-default.css",
      "@ibm/plex-mono/css/ibm-plex-mono-default.css",
      resolve("./studio-theme.css"),
      resolve("./carbon.scss"),
    ];
    nuxt.options.css.unshift(
      ...styles.filter((style) => !nuxt.options.css.includes(style)),
    );
    nuxt.options.build.transpile.push("@galadril/ui");
    for (const directory of ["components", "patterns"]) {
      addComponentsDir({
        path: resolve(`./${directory}`),
        prefix: "Ui",
        pathPrefix: false,
        extensions: ["vue"],
      });
    }
    nuxt.hook("tailwindcss:config", (config: Partial<Config>) => {
      config.presets = [...(config.presets ?? []), preset];
      const files = Array.isArray(config.content)
        ? config.content
        : (config.content?.files ?? []);
      files.push(resolve("./**/*.vue"), resolve("./**/*.ts"));
      if (!config.content) config.content = files;
    });
    await installModule("@nuxtjs/tailwindcss");
    nuxt.options.postcss.plugins["tailwindcss/nesting"] = false;
  },
});

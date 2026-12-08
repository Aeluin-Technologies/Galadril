import { deepStrictEqual, equal, ok } from "node:assert/strict";
import { test } from "node:test";
import {
  filterPlugins,
  getFixtureAccess,
  pluginCatalog,
  type PluginId,
} from "./catalog.ts";

test("the demonstration catalog searches the inventory and applies all filters", () => {
  equal(filterPlugins({ search: "  libREjustice " }).at(0)?.id, "law");
  deepStrictEqual(
    filterPlugins({
      search: "mail",
      kind: "connector",
      status: "deployed",
    }).map(({ id }) => id),
    ["utils"],
  );
  deepStrictEqual(filterPlugins({ search: "mail", kind: "model" }), []);
  deepStrictEqual(
    filterPlugins({ kind: "widget", status: "available" }).map(({ id }) => id),
    ["signal-analytics"],
  );
});

test("permissions describe metadata, local configuration and approval independently", () => {
  equal(getFixtureAccess("reviewer", "configure"), false);
  equal(getFixtureAccess("reviewer", "inspect"), true);
  equal(getFixtureAccess("maintainer", "configure"), true);
});

test("fixtures keep stable IDs and reference existing plugin dependencies", () => {
  const ids = new Set<PluginId>(pluginCatalog.map(({ id }) => id));
  equal(ids.size, pluginCatalog.length);
  const capabilities = pluginCatalog.flatMap(
    ({ capabilities }) => capabilities,
  );
  equal(new Set(capabilities.map(({ id }) => id)).size, capabilities.length);
  for (const plugin of pluginCatalog) {
    for (const dependency of plugin.dependencies) ok(ids.has(dependency));
  }
});

import assert from "node:assert/strict";
import test from "node:test";
import {
  parseMarketplaceMarkdown,
  parsePluginMarketplace,
  validInstallationParameters,
} from "../app/utils/marketplace.ts";

const capability = {
  capabilityId: "fixture.observe",
  version: "1.0.0",
  state: "available",
  canManage: true,
  marketplace: {
    name: "Instrument observations",
    description: "Collect and inspect readings",
    publisher: "Fixture lab",
    origin: "community",
  },
};

// Static one-pixel PNG. The digest covers the exact bytes approved for display.
const png =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR42mMAAQAABQABDQottAAAAABJRU5ErkJggg==";

const digest = async (value: string): Promise<string> => {
  const bytes = Uint8Array.from(atob(value), (char) => char.charCodeAt(0));
  return Buffer.from(await crypto.subtle.digest("SHA-256", bytes)).toString(
    "hex",
  );
};

test("operator metadata accepts a verified PNG and rejects substituted bytes and unsolicited fields", async () => {
  const illustration = {
    sha256: await digest(png),
    alt: "Instrument view",
    png,
  };
  const entry = {
    ...capability,
    marketplace: {
      ...capability.marketplace,
      illustrations: [
        illustration,
        { ...illustration, sha256: "0".repeat(64) },
        { ...illustration, url: "https://example.org/pixel.png" },
      ],
    },
  };
  const [parsed] = await parsePluginMarketplace(JSON.stringify([entry]));
  assert.equal(parsed?.marketplace.illustrations?.length, 1);
  assert.equal(
    parsed?.marketplace.illustrations?.[0]?.source,
    `data:image/png;base64,${png}`,
  );
  const altered = {
    ...entry,
    marketplace: { ...entry.marketplace, css: "body { display: none; }" },
  };
  assert.deepEqual(await parsePluginMarketplace([altered]), []);
});

test("unknown or conflicting activation data cannot drive a marketplace action", async () => {
  assert.deepEqual(await parsePluginMarketplace([capability, capability]), []);
  assert.deepEqual(
    await parsePluginMarketplace([{ ...capability, state: "active" }]),
    [],
  );
  assert.deepEqual(
    await parsePluginMarketplace([
      { ...capability, state: "unapproved", revision: false },
    ]),
    [],
  );
});

test("documentation exposes only supported nodes and read-only external destinations", () => {
  const source = [
    "# Instructions",
    "<img src=https://example.org/pixel.png>",
    "[Continue](https://docs.example.org/guide)",
    "[Log in](https://studio.example.org/login)",
    "[Confirm](javascript:alert%281%29)",
    "![external](https://example.org/pixel.png)",
    `![approved](sha256:${"f".repeat(64)})`,
    "| Field | Result |\n| --- | --- |\n| A | 1 |",
    "",
    "```html",
    "<script>sample</script>",
    "```",
  ].join("\n\n");
  const document = JSON.stringify(
    parseMarketplaceMarkdown(source, "https://studio.example.org"),
  );
  assert.match(document, /<img src=https:\/\/example\.org\/pixel\.png>/);
  assert.match(document, /"href":"https:\/\/docs\.example\.org\/guide"/);
  assert.doesNotMatch(document, /"href":"https:\/\/studio\.example\.org/);
  assert.doesNotMatch(document, /"href":"javascript:/);
  assert.doesNotMatch(document, /"src":"https:/);
  assert.match(document, /"kind":"illustration"/);
  assert.match(document, /"kind":"table"/);
  assert.match(document, /<script>sample<\/script>/);
});

test("documents impose size and nesting limits", () => {
  assert.deepEqual(parseMarketplaceMarkdown("a".repeat(40000)), []);
  assert.deepEqual(parseMarketplaceMarkdown(">".repeat(30) + "nested"), []);
});

const installation = {
  version: 1,
  inputs: [
    {
      id: "batch",
      label: "Batch size",
      type: "integer",
      required: true,
      min: 1,
      max: 50,
    },
    {
      id: "mode",
      label: "Interval",
      type: "select",
      required: true,
      options: ["Daily", "Hourly"],
    },
    {
      id: "enabled",
      label: "Report enabled",
      type: "boolean",
      required: false,
    },
    { id: "caption", label: "Caption", type: "text", required: false },
  ],
  dependencies: [{ capabilityId: "fixture.input", version: "2.0.0" }],
  outputs: ["Observations"],
};
const configurable = {
  ...capability,
  releaseSha256: "a".repeat(64),
  marketplace: { ...capability.marketplace, installation },
};

test("installation metadata and active parameters are bound to an exact release", async () => {
  const values = { batch: 7, mode: "Daily", enabled: false };
  const [parsed] = await parsePluginMarketplace([
    {
      ...configurable,
      state: "active",
      revision: "c04ee6f3-0d06-4fc7-b189-9d861ec57d9c",
      parameters: values,
    },
  ]);
  assert.ok(parsed);
  assert.equal(parsed.releaseSha256, configurable.releaseSha256);
  assert.deepEqual(parsed.parameters, values);
  assert.deepEqual(parsed.marketplace.installation, installation);
  assert.equal(validInstallationParameters(parsed.marketplace, values), true);
  assert.equal(
    validInstallationParameters(parsed.marketplace, { batch: 7 }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, { ...values, batch: 7.5 }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, { ...values, batch: 51 }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, {
      ...values,
      mode: "Other",
    }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, {
      ...values,
      enabled: "false",
    }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, {
      ...values,
      caption: " ",
    }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, {
      ...values,
      caption: "A".repeat(129),
    }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, {
      ...values,
      unknown: true,
    }),
    false,
  );
  assert.equal(
    validInstallationParameters(parsed.marketplace, {
      ...values,
      constructor: true,
    }),
    false,
  );
});

test("disallowed installation inputs are rejected while available releases can omit parameters", async () => {
  assert.equal(
    (await parsePluginMarketplace([configurable]))[0]?.parameters,
    undefined,
  );
  for (const update of [
    { outputs: [], inputs: [], dependencies: [] },
    {
      inputs: [
        { id: "api_token", type: "text", label: "Token", required: true },
      ],
    },
    {
      inputs: [
        {
          id: "constructor",
          type: "boolean",
          label: "Settings",
          required: true,
        },
      ],
    },
    {
      inputs: [
        {
          id: "x",
          type: "text",
          label: "Caption",
          required: false,
          default: "sample",
        },
      ],
    },
    {
      inputs: [
        {
          id: "x",
          type: "integer",
          label: "Count",
          required: false,
          min: 2,
          max: 1,
        },
      ],
    },
    {
      inputs: [
        {
          id: "x",
          type: "select",
          label: "Mode",
          required: true,
          options: ["A", "A"],
        },
      ],
    },
    {
      dependencies: [
        { capabilityId: "fixture.input", version: "1" },
        { capabilityId: "fixture.input", version: "2" },
      ],
    },
  ]) {
    assert.deepEqual(
      await parsePluginMarketplace([
        {
          ...configurable,
          marketplace: {
            ...configurable.marketplace,
            installation: { ...installation, ...update },
          },
        },
      ]),
      [],
    );
  }
  assert.deepEqual(
    await parsePluginMarketplace([
      { ...configurable, releaseSha256: "A".repeat(64) },
    ]),
    [],
  );
  assert.deepEqual(
    await parsePluginMarketplace([
      {
        ...configurable,
        canManage: false,
        state: "active",
        revision: "c04ee6f3-0d06-4fc7-b189-9d861ec57d9c",
        parameters: { batch: 7, mode: "Daily" },
      },
    ]),
    [],
  );
});

test("recovery requires a complete durable installation and a current revision", async () => {
  const disabled = {
    ...capability,
    state: "disabled",
    revision: crypto.randomUUID(),
    installationId: crypto.randomUUID(),
    installationVersion: "0.1.0",
  };
  const [release] = await parsePluginMarketplace([disabled]);
  assert.equal(release?.installationId, disabled.installationId);
  for (const change of [
    { revision: undefined },
    { state: "available" },
    { installationVersion: undefined },
    { installationId: "bad" },
  ])
    assert.deepEqual(
      await parsePluginMarketplace([{ ...disabled, ...change }]),
      [],
    );
});

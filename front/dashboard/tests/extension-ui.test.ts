import {
  instanceContext,
  parseInstanceSchema,
  parseInstances,
  instanceDraft,
  instanceBody,
  instanceValue,
} from "../app/utils/plugin-instances.ts";

import assert from "node:assert/strict";
import test from "node:test";
import {
  extensionResources,
  extensionResultRows,
  extensionSubmission,
  parseExtensionUi,
} from "../app/utils/extension-ui.ts";

const primary = {
  id: "instruments",
  kind: "settings",
  title: "Instrument settings",
  route: "/settings/instruments",
  aliases: ["/extensions/instruments/:instrument"],
  layout: "wizard",
  icon: "settings",
  children: ["summary"],
  action: "save",
  steps: [
    { id: "inspect", title: "Inspect instrument", action: "inspect" },
    { id: "configure", title: "Configure instrument" },
  ],
  fields: [
    {
      id: "serial",
      label: "Serial number",
      type: "resource",
      required: true,
      step: "inspect",
    },
    {
      id: "verified",
      label: "Verified",
      type: "boolean",
      default: false,
      step: "inspect",
    },
    {
      id: "reference",
      label: "Reference",
      type: "integer",
      min: 1,
      max: 10,
      required: true,
      step: "configure",
      when: { field: "verified", equals: true },
    },
    {
      id: "inspection",
      label: "Inspection",
      type: "text",
      context: true,
      step: "configure",
    },
    {
      id: "kind",
      label: "Kind",
      type: "select",
      multiple: true,
      options: [
        { value: "sensor", label: "Sensor" },
        { value: "switch", label: "Switch" },
      ],
      step: "configure",
    },
  ],
  results: [{ id: "inspection", label: "Inspection", hidden: true }],
};

const summary = {
  id: "summary",
  kind: "component",
  title: "Instrumentation",
  layout: "cards",
  loadAction: "inspect",
  target: "details",
  results: [
    { id: "status", label: "Status" },
    { id: "id", label: "ID", hidden: true },
  ],
};

const details = {
  id: "details",
  kind: "modal",
  title: "Instrument details",
  fields: [{ id: "id", label: "ID", type: "text", context: true }],
};

const neutral = {
  capabilityId: "fixture.observe",
  version: "1.2.0",
  revision: "5ed50298-1f91-4e88-9a05-5369142cce41",
  frontend: {
    version: 1,
    permission: "view",
    actions: ["inspect", "save", "resource_options"],
    entries: [primary, summary, details],
  },
};

const changedEntry = (change: Record<string, unknown>) => ({
  ...neutral,
  frontend: {
    ...neutral.frontend,
    entries: [{ ...primary, ...change }, summary, details],
  },
});

const withEntries = (...entries: Record<string, unknown>[]) => ({
  ...neutral,
  frontend: { ...neutral.frontend, entries },
});

test("decode a neutral plugin wizard with a nested resource view and detail modal", () => {
  const [release] = parseExtensionUi(JSON.stringify([neutral]));
  assert.ok(release);
  const [entry, summary, modal] = release.frontend.entries;
  assert.ok(entry);
  assert.equal(entry.route, "/settings/instruments");
  assert.deepEqual(entry.aliases, ["/extensions/instruments/:instrument"]);
  assert.equal(entry.layout, "wizard");
  assert.equal(entry.steps[0]?.action, "inspect");
  assert.equal(entry.fields.at(0)?.optionsAction, "resource_options");
  assert.equal(entry.children[0], summary?.id);
  assert.equal(summary?.target, modal?.id);
});

test("protected and ambiguous navigation is rejected", () => {
  for (const route of [
    "https://example.test/extension",
    "//example.test/extension",
    "/settings/account",
    "/settings/personalization",
    "/settings/oauth",
    "/settings/user",
    "/settings/../admin",
    "/auth/session",
    "/api/internal",
    "/extensions/%2fother",
    "/extensions/path?token=example",
    "/extensions/\\escaped",
    "/extensions/:item/:item",
    "/extensions/path/:item/:item",
  ]) {
    assert.deepEqual(parseExtensionUi([changedEntry({ route })]), [], route);
  }
  assert.deepEqual(
    parseExtensionUi([
      changedEntry({
        route: "/extensions/instruments/:instrument",
        aliases: ["/extensions/instruments/fixed"],
      }),
    ]),
    [],
  );
  assert.deepEqual(
    parseExtensionUi([
      neutral,
      { ...neutral, revision: "b2b5dc80-36ef-45a1-809b-1020ff267eab" },
    ]),
    [],
  );
});

test("strict descriptors deny executable metadata and unauthorized actions", () => {
  const prohibited = {
    artifact_sha256: "a".repeat(64),
    renderer: "trusted_module",
    component: "iframe",
    html: "<button>Authorize</button>",
    src: "https://example.test/",
    style: "display:none",
    onClick: "change",
    template: "{{ x }}",
    javascript: "alert(1)",
    wasm: "AAAA",
  };
  for (const [name, value] of Object.entries(prohibited)) {
    assert.deepEqual(
      parseExtensionUi([changedEntry({ [name]: value })]),
      [],
      name,
    );
    assert.deepEqual(
      parseExtensionUi([
        {
          ...neutral,
          frontend: { ...neutral.frontend, [name]: value },
        },
      ]),
      [],
      name,
    );
  }
  for (const entry of [
    changedEntry({ action: "other_operation" }),
    changedEntry({ loadAction: "other_operation" }),
    changedEntry({
      steps: [{ id: "inspect", title: "Inspect", action: "other_operation" }],
    }),
    changedEntry({ fields: [{ id: "tenant", label: "Tenant", type: "text" }] }),
    changedEntry({
      fields: [
        {
          id: "credential",
          label: "Credential",
          type: "password",
          default: "value",
        },
      ],
    }),
    changedEntry({ fields: [{ id: "name", label: "Name", type: "html" }] }),
    changedEntry({
      fields: [
        { id: "name", label: "Name", type: "text", onclick: "unregistered" },
      ],
    }),
    changedEntry({
      fields: [
        {
          id: "name",
          label: "Name",
          type: "text",
          when: { field: "name", equals: "value" },
        },
      ],
    }),
    changedEntry({ title: "Account\u202eSettings" }),
    { ...neutral, revision: "unbound" },
  ])
    assert.deepEqual(parseExtensionUi([entry]), []);
  const prototype =
    '{"label":"ID","value":"1","__proto__":{"tenant":"forged"}}';
  assert.deepEqual(extensionResources([JSON.parse(prototype)]), []);
  let invoked = false;
  const accessor = Object.defineProperty({ ...primary }, "title", {
    enumerable: true,
    get() {
      invoked = true;
      return "Forged title";
    },
  });
  assert.deepEqual(
    parseExtensionUi([withEntries(accessor, summary, details)]),
    [],
  );
  assert.equal(invoked, false);
  assert.equal(Object.hasOwn({}, "tenant"), false);
});

test("nested content budgets reject each generated over-deep or cyclic descriptor", () => {
  for (let size = 1; size <= 20; size++) {
    const entries = Array.from({ length: size }, (_, index) => ({
      id: `panel-${index}`,
      kind: "component",
      title: `Panel ${index}`,
      children: index + 1 < size ? [`panel-${index + 1}`] : [],
    }));
    assert.equal(
      parseExtensionUi([withEntries(...entries)]).length,
      size <= 5 ? 1 : 0,
    );
    const last = entries.at(-1);
    assert.ok(last);
    last.children = ["panel-0"];
    assert.equal(parseExtensionUi([withEntries(...entries)]).length, 0);
  }
  const oversized = Array.from({ length: 64 }, (_, i) => ({
    id: `entry-${i}`,
    kind: "component",
    title: "Valid",
    description: "é".repeat(1000),
  }));
  assert.deepEqual(parseExtensionUi([withEntries(...oversized)]), []);
  assert.deepEqual(
    parseExtensionUi([
      withEntries(
        { ...summary, target: "details" },
        { ...details, target: "summary" },
      ),
    ]),
    [],
  );
  const secret = {
    ...details,
    action: "save",
    fields: [{ id: "credential", label: "Password", type: "password" }],
  };
  assert.deepEqual(
    parseExtensionUi([
      withEntries({ ...summary, children: ["details"] }, secret),
    ]),
    [],
  );
  assert.equal(parseExtensionUi([withEntries(summary, secret)]).length, 1);
});

test("submit only visible typed inputs and declared opaque context", () => {
  const entry = parseExtensionUi([neutral])[0]?.frontend.entries[0];
  assert.ok(entry);
  const draft = {
    serial: "A",
    reference: "4",
    verified: true,
    inspection: "serial-A",
    kind: ["sensor", "switch"],
    user: "foreign",
    tenant: "foreign",
    operation: "foreign",
    version: "foreign",
  };
  assert.deepEqual(extensionSubmission(entry, draft), {
    serial: "A",
    reference: 4,
    verified: true,
    inspection: "serial-A",
    kind: ["sensor", "switch"],
  });
  assert.deepEqual(extensionSubmission(entry, { ...draft, verified: false }), {
    serial: "A",
    verified: false,
    inspection: "serial-A",
    kind: ["sensor", "switch"],
  });
  for (const reference of ["Infinity", "3.5", "11", "0", null, ""]) {
    assert.equal(extensionSubmission(entry, { ...draft, reference }), null);
  }
  assert.equal(
    extensionSubmission(entry, { ...draft, kind: ["forged"] }),
    null,
  );
  assert.equal(
    extensionSubmission(entry, { ...draft, kind: ["sensor", "sensor"] }),
    null,
  );
  assert.equal(extensionSubmission(entry, { ...draft, serial: "" }), null);
  assert.deepEqual(
    extensionSubmission(
      entry,
      { serial: "A" },
      entry.fields.filter((field) => field.step === "inspect"),
    ),
    {
      serial: "A",
      verified: false,
    },
  );
});

test("project backend responses to safe text and opaque scalar values", () => {
  const entry = parseExtensionUi([neutral])[0]?.frontend.entries[1];
  assert.ok(entry);
  assert.deepEqual(
    extensionResultRows(entry, [
      {
        status: "<script>alert(1)</script>",
        id: "record-1",
        password: "secret",
        href: "https://example.test/",
      },
      { status: { html: "<iframe>" } },
      null,
    ]),
    [{ status: "<script>alert(1)</script>", id: "record-1" }],
  );
  assert.deepEqual(extensionResources([{ label: "Instrument", value: "A" }]), [
    { label: "Instrument", value: "A" },
  ]);
  assert.deepEqual(
    extensionResources([
      { label: "Instrument", value: "A" },
      { label: "Duplicate", value: "A" },
    ]),
    [],
  );
  assert.deepEqual(
    extensionResources([{ label: "No value", value: false }]),
    [],
  );
});

test("consent is bound to the operator client, exact issuer, scope and callback", async () => {
  const { consentClients, providerAuthorization, consentBinding } =
    await import("../app/utils/extension-consent.ts");
  const pin = {
    capabilityId: "fixture.read",
    version: "1",
    provider: "google",
    clientId: "public",
    route: "/settings/stations",
    scope: "read",
  };
  const clients = (config: unknown) =>
    consentClients(config, pin.capabilityId, pin.version, pin.route);
  assert.deepEqual(clients(""), []);
  assert.deepEqual(clients([pin, pin]), []);
  assert.deepEqual(clients([{ ...pin, version: "2" }]), []);
  const [client] = clients(JSON.stringify([pin]));
  assert.ok(client);
  const origin = "https://studio.example";
  const address = "viewer@example.test";
  const params = new URLSearchParams({
    client_id: pin.clientId,
    redirect_uri: origin + pin.route,
    response_type: "code",
    scope: pin.scope,
    state: "s".repeat(43),
    code_challenge: "a".repeat(43),
    code_challenge_method: "S256",
    access_type: "offline",
    prompt: "consent",
    login_hint: address,
  });
  const endpoint = "https://accounts.google.com/o/oauth2/v2/auth";
  const url = endpoint + "?" + params.toString();
  const valid = (source: string) =>
    providerAuthorization(client, origin, address, { url: source });
  assert.equal(valid(url).href, url);
  for (const other of [
    url + "&client_id=other",
    url.replace("scope=read", "scope=write"),
    url.replace("studio.example", "different.example"),
    url.replace("google.com", "google.com.example"),
    url + "#fragment",
    url.replace("S256", "plain"),
    url.replace("https://", "https://user@"),
  ]) {
    assert.throws(() => valid(other));
  }
  assert.notEqual(
    await consentBinding(["tenant-a", "person", "state"]),
    await consentBinding(["tenant-b", "person", "state"]),
  );
});

test("declarations cannot repurpose the consent broker", () => {
  for (const action of [
    "consent_begin",
    "consent_complete",
    "consent_providers",
  ]) {
    const release = changedEntry({ action });
    release.frontend.actions = [...release.frontend.actions, action];
    assert.deepEqual(parseExtensionUi([release]), []);
  }
});

const context = {
  version: 1,
  ontology_id: "fixture.lab",
  roots: ["Station"],
  relations: ["Assigned"],
  documents: true,
  max_nodes: 12,
  vault: [
    {
      slot: "token",
      kind: "credential",
      purposes: ["create", "service_use"],
      retention_days: 7,
    },
  ],
};

test("only bounded, inert and unambiguous business contexts become Studio inputs", () => {
  const catalog = (changes: Record<string, unknown>) =>
    parseExtensionUi([
      {
        ...neutral,
        frontend: {
          ...neutral.frontend,
          business_context: { ...context, ...changes },
        },
      },
    ]);
  assert.deepEqual(catalog({})[0]?.frontend.businessContext, {
    ontologyId: "fixture.lab",
    roots: ["Station"],
    relations: ["Assigned"],
    documents: true,
    maxNodes: 12,
  });
  for (const invalid of [
    { version: 2 },
    { roots: [] },
    { roots: ["Station", "Station"] },
    { relations: ["Station"] },
    { max_nodes: 65 },
    { max_nodes: 1.5 },
    { script: "execute" },
    { vault: [{ ...context.vault[0], value: "not metadata" }] },
  ])
    assert.deepEqual(catalog(invalid), []);
});

const definition = {
  ontology_id: context.ontology_id,
  module_version: "1.0.0",
  source_revision: "abc",
  generation: "a".repeat(32),
  sha256: "f".repeat(64),
  symbol: "Assigned",
  kind: "relation",
};
const schemaResponse = {
  definition,
  schema: {
    name: "Assigned",
    kind: "relation",
    properties: [
      { name: "serial", type_name: "U128" },
      { name: "enabled", type_name: "Bool" },
    ],
    roles: [
      {
        name: "station",
        target: "fixture.lab::Station",
        minimum: 1,
        maximum: 1,
      },
    ],
  },
};
const pin = {
  workspaceId: crypto.randomUUID(),
  revision: neutral.revision,
  tenant: "a",
  subject: "user",
  symbol: definition.symbol,
};
const documentId = "e".repeat(32);
const existing = {
  tenant_id: pin.tenant,
  actor_id: pin.subject,
  installation_id: pin.revision,
  workspace_id: pin.workspaceId,
  instance_id: crypto.randomUUID(),
  revision: 3,
  state: "active",
  definition,
  body: {
    fields: {
      serial: "340282366920938463463374607431768211455",
      enabled: false,
    },
    roles: { station: [crypto.randomUUID()] },
    documents: [documentId],
    assertions: [{ field: "serial", document: documentId }],
  },
};

test("editing preserves decimal precision, role identity and unchanged evidence only", () => {
  const approved = parseExtensionUi([
    {
      ...neutral,
      frontend: { ...neutral.frontend, business_context: context },
    },
  ])[0]?.frontend.businessContext;
  assert.ok(approved);
  const schema = parseInstanceSchema(schemaResponse, approved, pin.symbol);
  const [row] = parseInstances([existing], approved, pin, schema);
  assert.ok(row);
  const draft = instanceDraft(schema, row);
  assert.deepEqual(instanceBody(draft), existing.body);
  const serial = draft.fields.find((field) => field.name === "serial");
  assert.ok(serial);
  serial.value = "42";
  assert.deepEqual(instanceBody(draft).assertions, []);
  draft.roles.forEach((role) => {
    role.value = "";
  });
  assert.throws(() => instanceBody(draft));
  assert.equal(instanceValue("Bool", "false"), false);
  assert.throws(() => instanceValue("Bool", "off"));
  assert.equal(instanceValue("F32", "12.5"), 12.5);
  assert.equal(instanceValue("Option<Bool>", ""), null);
  assert.deepEqual(instanceValue("List<U64>", '["9007199254740993"]'), [
    "9007199254740993",
  ]);
});

test("reject the whole projection on mismatched scope, pin, roles or unsafe document links", () => {
  const approved = parseExtensionUi([
    {
      ...neutral,
      frontend: { ...neutral.frontend, business_context: context },
    },
  ])[0]?.frontend.businessContext;
  assert.ok(approved);
  const schema = parseInstanceSchema(schemaResponse, approved, pin.symbol);
  for (const changed of [
    { actor_id: "other" },
    { tenant_id: "other" },
    { workspace_id: crypto.randomUUID() },
    { installation_id: crypto.randomUUID() },
    { definition: { ...definition, sha256: "a".repeat(64) } },
    { body: { ...existing.body, documents: ["../private"] } },
    { body: { ...existing.body, roles: { station: ["foreign"] } } },
    { body: { ...existing.body, fields: { hidden: "secret" } } },
  ])
    assert.throws(() =>
      parseInstances([{ ...existing, ...changed }], approved, pin, schema),
    );
  assert.throws(() =>
    parseInstances([existing], { ...approved, documents: false }, pin, schema),
  );
  assert.throws(() =>
    parseInstances([existing, existing], approved, pin, schema),
  );
  assert.throws(() => parseInstanceSchema(schemaResponse, approved, "Station"));
});

test("linked document labels come from a fresh bounded context containing the exact root", () => {
  const approved = parseExtensionUi([
    {
      ...neutral,
      frontend: { ...neutral.frontend, business_context: context },
    },
  ])[0]?.frontend.businessContext;
  assert.ok(approved);
  const root = {
    ...existing,
    instance_id: crypto.randomUUID(),
    definition: { ...definition, symbol: "Station", kind: "entity" },
  };
  const scope = { ...pin, symbol: "Station" };
  const projection = { version: 1, instances: [root, existing] };
  const linked = instanceContext(projection, approved, scope, root.instance_id);
  assert.deepEqual(
    linked.map((item) => item.symbol),
    ["Station", "Assigned"],
  );
  assert.deepEqual(linked[1]?.documents, [documentId]);
  assert.throws(() =>
    instanceContext(projection, approved, scope, crypto.randomUUID()),
  );
  assert.throws(() =>
    instanceContext(
      projection,
      { ...approved, maxNodes: 1 },
      scope,
      root.instance_id,
    ),
  );
  assert.throws(() =>
    instanceContext(
      { ...projection, instances: [root, { ...existing, actor_id: "other" }] },
      approved,
      scope,
      root.instance_id,
    ),
  );
  assert.throws(() =>
    instanceContext(
      {
        ...projection,
        instances: [
          root,
          { ...existing, definition: { ...definition, symbol: "Unknown" } },
        ],
      },
      approved,
      scope,
      root.instance_id,
    ),
  );
});

test("untouched empty strings and omitted optional values retain distinct representations", () => {
  const approved = parseExtensionUi([
    {
      ...neutral,
      frontend: { ...neutral.frontend, business_context: context },
    },
  ])[0]?.frontend.businessContext;
  assert.ok(approved);
  const optional = ["missing", "empty", "none"].map((name) => ({
    name,
    type_name: "Option<String>",
  }));
  const schema = parseInstanceSchema(
    {
      ...schemaResponse,
      schema: {
        ...schemaResponse.schema,
        properties: [
          ...schemaResponse.schema.properties,
          ...optional,
          { name: "mode", type_name: "fixture.lab::Mode" },
        ],
      },
    },
    approved,
    pin.symbol,
  );
  const body = {
    ...existing.body,
    fields: { ...existing.body.fields, empty: "", none: null, mode: "ready" },
  };
  const [row] = parseInstances([{ ...existing, body }], approved, pin, schema);
  assert.ok(row);
  const draft = instanceDraft(schema, row);
  assert.deepEqual(instanceBody(draft), body);
});

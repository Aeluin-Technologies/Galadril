import { compareRuns } from "../app/utils/analytics/study.ts";
import {
  knowledgeSelector,
  previousProof,
  certifiedResult,
} from "../app/utils/plugin-knowledge.ts";
import {
  instanceContext,
  orderPage,
  projectWorkspace,
  pluginQuestion,
  fieldConsent,
  parseVaultReceipt,
  rankedContext,
  linkedPassages,
  parseInstanceSchema,
  parseInstances,
  instanceDraft,
  referenceSymbol,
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

test("analytics-only approved templates cannot carry selectors or executable content", () => {
  const frontend = {
    version: 1,
    permission: "view",
    actions: [],
    entries: [],
    analytics: {
      visualizations: ["chart"],
      dashboards: [
        {
          id: "analysis",
          definition: {
            version: 1,
            title: "Readings",
            sources: [
              {
                id: "obs",
                label: "Events",
                grain: "observation",
                input: { kind: "events", fields: ["region", "reading"] },
              },
            ],
            fields: [
              { id: "region", label: "Region", source: "obs", kind: "text" },
              {
                id: "reading",
                label: "Reading",
                source: "obs",
                kind: "decimal",
                unit: "m",
              },
            ],
            measures: [
              {
                id: "avg",
                source: "obs",
                label: "Mean",
                field: "reading",
                op: "mean",
                unit: "m",
              },
            ],
            widgets: [
              {
                id: "by_region",
                title: "By region",
                kind: "chart",
                rows: ["region"],
                columns: [],
                measures: ["avg"],
              },
            ],
          },
        },
      ],
    },
  };
  const decode = (candidate: unknown) =>
    parseExtensionUi([{ ...neutral, frontend: candidate }]);
  const [release] = decode(frontend);
  assert.ok(release?.frontend.analytics);
  assert.equal(
    release.frontend.analytics.dashboards[0]?.definition.title,
    "Readings",
  );
  assert.deepEqual(decode({ ...frontend, analytics: undefined }), []);
  const { analytics } = frontend;
  for (const visualizations of [["table"], ["chart", "chart"], ["custom"]]) {
    assert.deepEqual(
      decode({ ...frontend, analytics: { ...analytics, visualizations } }),
      [],
    );
  }
  const [template] = analytics.dashboards;
  assert.ok(template);
  const [source] = template.definition.sources;
  assert.ok(source);
  const spec = {
    method: "detectors.Trace",
    version: "1.0.0",
    roles: [{ role: "activity", field: "name", optional: false }],
    parameters: { limit: 2 },
    transitions: [{ source: "A", target: "B" }],
  };
  const processRelease = (process: unknown, node = "", peer = node) =>
    decode({
      ...frontend,
      analytics: {
        ...analytics,
        dashboards: [
          {
            ...template,
            process,
            definition: {
              ...template.definition,
              sources: [
                {
                  ...source,
                  input: {
                    kind: "pipeline",
                    fields: [
                      "region=@table." + node + "stats.region",
                      "reading=@table." + peer + "stats.reading",
                    ],
                  },
                },
              ],
            },
          },
        ],
      },
    });
  assert.equal(
    processRelease(spec)[0]?.frontend.analytics?.dashboards[0]?.process?.method,
    "detectors.Trace",
  );
  const selected = "a".repeat(32) + ".";
  assert.equal(
    processRelease(spec, selected)[0]?.frontend.analytics?.dashboards[0]
      ?.process?.method,
    "detectors.Trace",
  );
  assert.deepEqual(processRelease(spec, selected, "b".repeat(32) + "."), []);
  for (const override of [
    { roles: [] },
    { method: "https://bad.org" },
    { parameters: { optional: "field" } },
    { roles: [...spec.roles, ...spec.roles] },
    { transitions: [{ source: "A", target: "B>C" }] },
    { code: "source" },
  ])
    assert.deepEqual(processRelease({ ...spec, ...override }), []);
  for (const title of ["<script>", "https://example.test", "a\u202eb"]) {
    const dashboards: typeof analytics.dashboards = [
      { ...template, definition: { ...template.definition, title } },
    ];
    assert.deepEqual(
      decode({ ...frontend, analytics: { ...analytics, dashboards } }),
      [],
    );
  }
  for (const extra of [
    { ids: ["event"] },
    { query: "select 1" },
    { script: "code" },
  ]) {
    const sources = [{ ...source, input: { ...source.input, ...extra } }];
    const dashboards: typeof analytics.dashboards = [
      { ...template, definition: { ...template.definition, sources } },
    ];
    assert.deepEqual(
      decode({ ...frontend, analytics: { ...analytics, dashboards } }),
      [],
    );
  }
});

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
    vault: [
      {
        slot: "token",
        kind: "credential",
        purposes: ["create", "service_use"],
        retentionDays: 7,
      },
    ],
  });
  const source = {
    capability_id: "source.input.data",
    version: "1.0",
    symbol: "Item",
    target: "Station",
  };
  assert.equal(catalog({ document_imports: [source] }).length, 1);
  const pinned = { ...source, source_digest_field: "sha256" };
  assert.equal(
    catalog({ document_imports: [pinned] })[0]?.frontend.businessContext
      ?.documentImports?.[0]?.sourceDigestField,
    "sha256",
  );
  for (const document_imports of [
    [source, pinned],
    [{ ...source, source_digest_field: "field.path" }],
    [{ ...source, source_digest_field: "" }],
    [{ ...source, source_digest_field: 42 }],
  ])
    assert.deepEqual(catalog({ document_imports }), []);
  assert.deepEqual(
    catalog({ model_fields: { Station: ["serial"] } })[0]?.frontend
      .businessContext?.modelFields,
    { Station: ["serial"] },
  );
  const query = {
    root: "Station",
    name: "canReach",
    program: "Paths",
    predicate: "Reach",
    arguments: ["A", "C"],
  };
  assert.deepEqual(
    catalog({ model_questions: [query] })[0]?.frontend.businessContext
      ?.modelQuestions,
    [query],
  );
  for (const model_questions of [
    [query, query],
    [{ ...query, name: "token" }],
    [{ ...query, root: "Elsewhere" }],
    [{ ...query, arguments: [] }],
    [{ ...query, proof: "bad" }],
  ])
    assert.deepEqual(catalog({ model_questions }), []);
  for (const model_fields of [
    { Unlisted: ["title"] },
    { Station: [] },
    { Station: ["serial", "serial"] },
    { Station: ["api_key"] },
    { Station: ["ownerId"] },
    { Station: ["credentialReference"] },
    { Station: ["document_id"] },
    { Station: Array.from({ length: 17 }, (_, index) => "field" + index) },
  ])
    assert.deepEqual(catalog({ model_fields }), []);
  assert.deepEqual(
    catalog({ documents: false, document_imports: [source] }),
    [],
  );
  assert.deepEqual(catalog({ document_imports: [source, source] }), []);
  for (const invalid of [
    { version: 2 },
    { roots: [] },
    { roots: ["Station", "Station"] },
    { relations: ["Station"] },
    { max_nodes: 65 },
    {
      document_imports: [
        {
          capability_id: "source",
          version: "1",
          symbol: "Item",
          target: "Unlisted",
        },
      ],
    },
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
  installationId: neutral.revision,
  tenant: "a",
  subject: "user",
  symbol: definition.symbol,
};
const documentId = "e".repeat(32);
const existing = {
  tenant_id: pin.tenant,
  actor_id: pin.subject,
  installation_id: pin.installationId,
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
  assert.equal(
    referenceSymbol("Option<Ref<fixture.lab::Station>>", approved),
    "Station",
  );
  assert.equal(
    referenceSymbol("Ref<foreign.lab::Station>", approved),
    undefined,
  );
  assert.equal(
    referenceSymbol("Ref<fixture.lab::Assigned>", approved),
    undefined,
  );
  draft.transfer = {
    capability_id: neutral.capabilityId,
    version: neutral.version,
    revision: neutral.revision,
    definition: schema.definition,
    instance_id: existing.instance_id,
    expected_revision: 3,
  };
  assert.throws(() => instanceBody(draft));
  draft.transfer = undefined;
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
  const first = linked[0];
  assert.ok(first);
  const scopeFields = { ...approved, modelFields: { Station: ["serial"] } };
  const reviewed = {
    ...scopeFields,
    modelQuestions: [
      {
        root: "Station",
        name: "canReach",
        program: "Paths",
        predicate: "Reach",
        arguments: ["A", "C"],
      },
    ],
  };
  assert.equal(
    fieldConsent(first, reviewed, ["canReach"], true)?.deduction,
    true,
  );
  assert.throws(() =>
    fieldConsent(first, reviewed, ["canReach", "serial"], true),
  );
  assert.throws(() => fieldConsent(first, reviewed, ["canReach"], false));
  const consent = fieldConsent(first, scopeFields, ["serial"], true);
  assert.deepEqual(consent, {
    consent: true,
    selectedFields: ["serial"],
    expectedRevision: first.revision,
    expectedDigest: first.sha256,
  });
  assert.equal(
    JSON.stringify(consent).includes(existing.body.fields.serial),
    false,
  );
  for (const serial of [
    root.instance_id,
    "See " + root.instance_id.replaceAll("-", ""),
  ]) {
    const changed = { ...root, body: { ...root.body, fields: { serial } } };
    const [item] = instanceContext(
      { version: 1, instances: [changed] },
      approved,
      scope,
      root.instance_id,
    );
    assert.ok(item);
    assert.throws(() => fieldConsent(item, scopeFields, ["serial"], true));
  }
  assert.throws(() => fieldConsent(first, scopeFields, ["serial"], false));
  assert.throws(() => fieldConsent(first, scopeFields, ["enabled"], true));
  assert.throws(() => fieldConsent(first, scopeFields, ["station"], true));
  assert.throws(() =>
    fieldConsent(first, scopeFields, ["serial", "serial"], true),
  );
  assert.equal(
    linked[1]?.values.find((field) => field.name === "serial")?.value,
    existing.body.fields.serial,
  );
  const hit = {
    source: "gol_association",
    instance_id: existing.instance_id,
    revision: existing.revision,
    rank: 1,
  };
  assert.deepEqual(rankedContext([hit], linked), [linked[1]]);
  const passage = {
    file: { id: documentId },
    sourceId: documentId,
    sourceChecksum: "checksum",
    unitId: "section",
    page: 1,
    start: 1,
    end: 3,
    text: "ab",
    eskgRefs: [],
  };
  const page = {
    hits: [passage],
    engine: "hipporag2",
    embeddingProfile: "profile",
    warnings: [],
  };
  assert.equal(linkedPassages(page, linked).hits[0]?.text, "ab");
  const foreign = "f".repeat(32);
  for (const change of [
    { file: { id: foreign }, sourceId: foreign },
    { sourceId: foreign },
    { end: 0 },
  ])
    assert.throws(() =>
      linkedPassages({ ...page, hits: [{ ...passage, ...change }] }, linked),
    );
  for (const change of [
    { instance_id: crypto.randomUUID() },
    { revision: 1 },
    { source: "other" },
    { rank: 2 },
  ])
    assert.throws(() => rankedContext([{ ...hit, ...change }], linked));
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

test("users can order the current page by ISO date without changing the cursor", () => {
  const values = ["2026-03-04", "2026-01-21", "2026-01-09"];
  const rows = values.map((value) => ({ fields: [{ name: "when", value }] }));
  const result = orderPage(rows, "when");
  assert.deepEqual(result, [rows[2], rows[1], rows[0]]);
  assert.equal(rows[0]?.fields[0]?.value, values[0]);
  assert.deepEqual(orderPage(rows, ""), rows);
});

test("a one-shot generation never takes arbitrary context or fields from the caller", () => {
  const [release] = parseExtensionUi([neutral]);
  assert.ok(release);
  const selection = {
    ...release,
    workspaceId: pin.workspaceId,
    instanceId: existing.instance_id,
    chatId: "not accepted",
  };
  const request = pluginQuestion(selection, "my-model", "Compare records");
  assert.deepEqual(request, {
    idempotencyKey: request.idempotencyKey,
    modelAlias: "my-model",
    prompt: "Compare records",
    temporary: true,
    pluginContext: {
      capabilityId: neutral.capabilityId,
      version: neutral.version,
      revision: neutral.revision,
      workspaceId: pin.workspaceId,
      instanceId: existing.instance_id,
    },
  });
  assert.equal(Object.hasOwn(request.pluginContext, "includeFacts"), false);
});
test("the vault form accepts only a matching, advancing handle without a value", () => {
  const handle = { reference: crypto.randomUUID(), revision: 1 };
  assert.deepEqual(parseVaultReceipt(handle), handle);
  assert.deepEqual(parseVaultReceipt({ ...handle, revision: 2 }, handle), {
    ...handle,
    revision: 2,
  });
  for (const change of [
    { value: "secret" },
    { revision: 2.5 },
    { reference: "bad" },
  ])
    assert.throws(() => parseVaultReceipt({ ...handle, ...change }));
  assert.throws(() => parseVaultReceipt(handle, handle));
  assert.throws(() =>
    parseVaultReceipt(
      { ...handle, reference: crypto.randomUUID(), revision: 2 },
      handle,
    ),
  );
});
test("project selectors can only originate from a canonical compact project identifier", () => {
  const id = crypto.randomUUID();
  assert.equal(projectWorkspace(id.replaceAll("-", "")), "project:" + id);
  for (const invalid of ["0".repeat(32), id, "project:" + id, "x".repeat(32)])
    assert.throws(() => projectWorkspace(invalid));
});
test("the activation is a live request pin independent of the installation and project", () => {
  const installationId = crypto.randomUUID();
  const release = {
    ...neutral,
    installationId,
    installationVersion: "1.0.0",
    frontend: { ...neutral.frontend, business_context: context },
  };
  assert.deepEqual(
    parseExtensionUi([{ ...release, installationId: undefined }]),
    [],
  );
  assert.deepEqual(
    parseExtensionUi([{ ...release, installationVersion: "!" }]),
    [],
  );
  const [active] = parseExtensionUi([release]);
  assert.equal(active?.installationId, installationId);
  const approved = active?.frontend.businessContext;
  assert.ok(approved);
  const schema = parseInstanceSchema(schemaResponse, approved, "Assigned");
  const shared = {
    ...pin,
    installationId,
    workspaceId: "project:" + pin.workspaceId,
  };
  const entry = {
    ...existing,
    installation_id: installationId,
    actor_id: shared.workspaceId,
  };
  assert.equal(
    parseInstances([entry], approved, shared, schema)[0]?.revision,
    3,
  );
  assert.throws(() =>
    parseInstances(
      [{ ...entry, installation_id: pin.installationId }],
      approved,
      shared,
      schema,
    ),
  );
  assert.throws(() =>
    parseInstances(
      [{ ...entry, actor_id: pin.subject }],
      approved,
      shared,
      schema,
    ),
  );
  assert.throws(() =>
    parseInstances([entry], approved, { ...pin, installationId }, schema),
  );
});

test("knowledge selects one tuple and never invents wildcards", () => {
  const selector = knowledgeSelector(" Paths ", "Reach", " A , B ");
  assert.deepEqual(selector, {
    program: "Paths",
    predicate: "Reach",
    arguments: ["A", "B"],
  });
  const longest = "a".repeat(64);
  assert.ok(
    knowledgeSelector(
      longest,
      longest,
      Array<string>(8).fill(longest).join(","),
    ),
  );
  for (const malformed of ["", "?", "_:", "1", "x\u202e", longest + "a"]) {
    assert.equal(knowledgeSelector(malformed, "P", "A"), undefined);
    assert.equal(knowledgeSelector("P", malformed, "A"), undefined);
    assert.equal(knowledgeSelector("P", "P", malformed), undefined);
  }
  for (const malformed of ["A,,B", "A,", ",A", "A,B,C,D,E,F,G,H,I"])
    assert.equal(knowledgeSelector("P", "P", malformed), undefined);
});

test("only a current complete response distinguishes the four knowledge outcomes", () => {
  const response = {
    status: "supported",
    revision: "7",
    proof: "cHJvb2Y",
    certificate: "Y2VydA",
  };
  for (const status of ["supported", "refuted", "conflicting", "unknown"]) {
    const expected = { ...response, status };
    const accepted = certifiedResult(expected, 7);
    assert.deepEqual(accepted, expected);
    assert.deepEqual(certifiedResult(expected, 7, accepted), expected);
  }
  const previous = certifiedResult(response, 7);
  for (const changed of [
    { status: "unknown" },
    { proof: "YQ" },
    { certificate: "YQ" },
  ])
    assert.throws(() =>
      certifiedResult({ ...response, ...changed }, 7, previous),
    );
  for (const invalid of [
    null,
    {},
    [],
    { ...response, diagnostic: "hidden" },
    { ...response, status: "denied" },
    { ...response, status: undefined },
    { ...response, revision: 7 },
    { ...response, revision: "07" },
    { ...response, revision: "8" },
    { ...response, proof: "A".repeat(1028) },
    { ...response, certificate: "A".repeat(10976) },
  ])
    assert.throws(() => certifiedResult(invalid, 7));
  for (const malformed of ["", false, {}, "AA+", "AA=", "AAAAA", "A_", "AAB"])
    for (const name of ["proof", "certificate"])
      assert.throws(() =>
        certifiedResult({ ...response, [name]: malformed }, 7),
      );
});

test("a saved proof follows only one correction of the exact source and record", () => {
  const selector = knowledgeSelector("Paths", "Reach", "A,B");
  assert.ok(selector);
  const saved = {
    instance: "one",
    generation: "generation",
    sourceRevision: "source",
    digest: "digest",
    revision: 7,
    selector,
    proof: "cHJvb2Y",
  };
  const root = {
    id: saved.instance,
    generation: saved.generation,
    sourceRevision: saved.sourceRevision,
    sha256: saved.digest,
    revision: 8,
  };
  assert.equal(previousProof(saved, root), saved);
  assert.equal(previousProof(undefined, root), undefined);
  for (const change of [
    { id: "two" },
    { generation: "other" },
    { sourceRevision: "other" },
    { sha256: "other" },
    { revision: 7 },
    { revision: 9 },
  ])
    assert.equal(previousProof(saved, { ...root, ...change }), undefined);
});

test("approved comparative studies require complete bilingual aligned runs", () => {
  const title = { en: "Rain", fr: "Pluie" };
  const run = { id: "dry", name: title, note: title, values: [0, 1] };
  const study = {
    id: "weather",
    title,
    context: title,
    assumptions: title,
    uncertainty: title,
    source: title,
    unit: title,
    periods: ["A", "B"],
    runs: [run, { ...run, id: "wet", name: { en: "Wet", fr: "Humide" } }],
  };
  const parse = (patch: object, entry: object = {}) =>
    parseExtensionUi([
      {
        ...neutral,
        frontend: {
          ...neutral.frontend,
          entries: [
            {
              id: "station",
              title: "Station",
              kind: "page",
              studies: [{ ...study, ...patch }],
              ...entry,
            },
          ],
        },
      },
    ]);
  assert.equal(parse({}).length, 1);
  assert.equal(parse({}, { action: "save" }).length, 0);
  for (const patch of [
    { title: { en: "Only" } },
    { title: { ...title, fr: "<svg>" } },
    { unit: { ...title, en: "https://example.org" } },
    { periods: ["A", "A"] },
    { runs: [run, run] },
    { execute: "alert()" },
  ]) {
    assert.deepEqual(parse(patch), []);
  }
  for (const values of [
    [],
    [1],
    [1, 2, 3],
    [1, Number.NaN],
    [1, null],
    [1, "1"],
    [false, 2],
  ]) {
    assert.deepEqual(parse({ runs: [{ ...run, values }] }), []);
  }
});

test("a linear draft edits only the chosen run within the declared range", () => {
  const title = { en: "Rain", fr: "Pluie" };
  const data = {
    id: "sky",
    title,
    context: title,
    unit: title,
    assumptions: title,
    source: title,
    uncertainty: title,
    linear: true,
    details: [],
    periods: ["A", "B"],
    runs: [
      { id: "a", name: title, note: title, values: [0, 1] },
      { id: "b", name: title, note: title, values: [3, 2] },
    ],
  };
  for (let step = -20; step <= 20; step++) {
    const actual = compareRuns(data, "a", "b", step / 10);
    assert.equal(actual?.rows[1]?.difference, step / 5 - 1);
  }
  for (const factor of [NaN, Infinity, -2.01, 2.01, "1", null])
    assert.equal(compareRuns(data, "a", "b", factor), undefined);
  assert.equal(compareRuns({ ...data, linear: false }, "a", "b", 0), undefined);
  assert.equal(compareRuns(data, "a", "c", 1), undefined);
});

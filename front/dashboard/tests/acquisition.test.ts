import assert from "node:assert/strict";
import { test } from "node:test";
import {
  acquisitionView,
  destinationKey,
  saveDraft,
  transitions,
} from "../app/utils/acquisition.ts";
import { connector, destination, spec } from "./acquisition-fixture.ts";
import { required } from "./support.ts";

const projection = {
  revision: "head",
  catalog: [connector],
  destinations: [{ ...destination, mediaTypes: [spec.mediaType] }],
  items: [],
};
const draft = {
  id: "weather",
  destination: destinationKey(destination),
  ...spec,
};

test("a draft pins the approved binding and rejects stale or injected choices", () => {
  const view = acquisitionView(projection);
  const tampered = {
    ...draft,
    classification: "public",
    purpose: "unsanctioned",
    group: "other",
    catalogVersion: "stale",
    endpoint: "private",
  };
  assert.deepEqual(saveDraft(view, tampered), {
    id: draft.id,
    action: "create",
    spec,
  });
  for (const field of Object.keys(destination)) {
    const changed = { ...destination, [field]: "changed" };
    const stale = { ...draft, destination: destinationKey(changed) };
    assert.equal(saveDraft(view, stale), undefined);
  }
  for (const patch of [
    { connection: "other" },
    { selection: "other" },
    { mediaType: "image/png" },
    { retentionDays: 31 },
    { intervalSeconds: 119 },
    { fileName: "../private" },
    { fileName: "bad..csv" },
    { fileName: "bad." },
    { id: "a".repeat(64) },
    { retentionDays: 3651 },
    { intervalSeconds: 86401 },
    { intervalSeconds: 1.5 },
  ]) {
    assert.equal(saveDraft(view, { ...draft, ...patch }), undefined);
  }
  for (const denied of [{ installed: false }, { authorized: false }]) {
    const catalog = [{ ...connector, ...denied }];
    const restricted = acquisitionView({ ...projection, catalog });
    assert.equal(saveDraft(restricted, draft), undefined);
  }
});

test("unknown states, diagnostics and invalid flags cannot enter Studio", () => {
  const item = {
    id: draft.id,
    version: "2",
    state: "validated",
    status: "testing",
    spec,
  };
  for (const invalid of [{ status: "private" }, { state: "unknown" }]) {
    const items = [{ ...item, ...invalid }];
    assert.throws(() => acquisitionView({ ...projection, items }));
  }
  const catalog = [{ ...connector, authorized: "true" }];
  assert.throws(() => acquisitionView({ ...projection, catalog }));
  const items = [{ ...item, diagnostics: "private" }];
  const view = acquisitionView({ ...projection, items });
  const source = required(view.items[0]);
  assert.deepEqual(source, item);
  assert.equal(saveDraft(view, draft), undefined);
  assert.deepEqual(transitions(source), ["revoke"]);
  assert.deepEqual(transitions({ ...source, state: "revoked" }), ["delete"]);
  assert.deepEqual(transitions({ ...source, state: "deleted" }), []);
});

test("the approved grant drives only closed selection and bounded numeric controls", async () => {
  const { sourceControls } = await import("../app/utils/acquisition.ts");
  const other = { ...destination, group: "other", mediaTypes: ["image/png"] };
  const view = acquisitionView({
    ...projection,
    destinations: [...projection.destinations, other],
  });
  const controls = sourceControls(view, draft);
  assert.deepEqual(
    controls.selects.map((field) => [
      field.key,
      field.options.map((option) => option.value),
    ]),
    [
      ["connection", ["lab-files"]],
      ["selection", ["weekly", "daily"]],
      ["destination", [destinationKey(destination)]],
      ["mediaType", ["text/csv"]],
    ],
  );
  assert.deepEqual(
    controls.numbers.map(({ key, min, max }) => [key, min, max]),
    [
      ["intervalSeconds", 120, 86400],
      ["retentionDays", 1, 30],
    ],
  );
  const stale = sourceControls(view, { ...draft, connection: "unknown" });
  assert.equal(stale.numbers.length, 0);
  assert.ok(stale.selects.slice(1).every((field) => !field.options.length));
  const denied = sourceControls(
    acquisitionView({
      ...projection,
      catalog: [{ ...connector, authorized: false }],
    }),
    draft,
  );
  assert.deepEqual(denied.selects, []);
  assert.deepEqual(denied.numbers, []);
});

test("a redacted binding permits only suspension, revocation and deletion", () => {
  const item = {
    id: "weather",
    version: "2",
    spec: null,
    status: "idle",
    state: "validated",
  };
  const view = acquisitionView({ ...projection, items: [item] });
  const source = required(view.items[0]);
  assert.equal(saveDraft(view, draft, source), undefined);
  assert.deepEqual(transitions(source), ["revoke"]);
  assert.deepEqual(transitions({ ...source, state: "draft" }), ["revoke"]);
  assert.deepEqual(transitions({ ...source, state: "suspended" }), ["revoke"]);
  assert.deepEqual(transitions({ ...source, state: "active" }), [
    "suspend",
    "revoke",
  ]);
  assert.deepEqual(transitions({ ...source, state: "revoked" }), ["delete"]);
});

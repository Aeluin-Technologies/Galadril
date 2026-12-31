/** Deterministic guest for conformance with Vision's four host-owned frames. */
import assert from "node:assert/strict";
import { stdin, stdout } from "node:process";
import { createInterface } from "node:readline";

const lines = createInterface({ input: stdin })[Symbol.asyncIterator]();
const worker = "generation-1";

async function read(id) {
  const { value, done } = await lines.next();
  assert.ok(!done && value.length < 4096);
  const request = JSON.parse(value);
  assert.equal(request.version, 1);
  assert.equal(request.id, id);
  return request.operation;
}

function reply(id, outcome = { type: "ack" }) {
  stdout.write(JSON.stringify({ version: 1, id, outcome }) + "\n");
}

assert.deepEqual(await read(1), {
  type: "start", worker, profile: "approved",
  resources: { cpu_millis: 1000, memory_bytes: 2 ** 28, gpu_millis: 0, vram_bytes: 0 },
});
reply(1);
assert.deepEqual(await read(2), { type: "load", worker, model: "no-model" });
reply(2);
const execute = await read(3);
const value = execute.input.data.value;
assert.ok(Number.isSafeInteger(value) && Number.isSafeInteger(value * value));
assert.deepEqual(execute, {
  type: "execute", worker, entrypoint: "square",
  input: {
    plugin_binding: {
      capability_id: "example.square", capability_version: "1.0.0",
      publication_sha256: "a".repeat(64), artifact_sha256: "b".repeat(64),
    },
    parameters: {}, data: { value },
  },
});
reply(3, {
  type: "result",
  output: { type: "completed", output: { proposal: { square: value * value } } },
});
assert.deepEqual(await read(4), { type: "destroy", worker });
reply(4);
assert.ok((await lines.next()).done);

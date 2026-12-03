import assert from "node:assert/strict";
import {
  mkdirSync,
  mkdtempSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { stageFrontend } from "./stage.ts";

const withSandbox = (run: (sources: string, stages: string) => void): void => {
  const root = mkdtempSync(join(tmpdir(), "galadril-stage-test-"));
  const previous = process.env.TEST_TMPDIR;
  const sources = join(root, "front");
  const stages = join(root, "stages");

  try {
    mkdirSync(join(sources, "ui"), { recursive: true });
    mkdirSync(stages);
    process.env.TEST_TMPDIR = stages;

    run(sources, stages);
  } finally {
    if (previous === undefined) delete process.env.TEST_TMPDIR;
    else process.env.TEST_TMPDIR = previous;

    rmSync(root, { recursive: true, force: true });
  }
};

await test("removes a partially staged workspace when linking fails", () => {
  withSandbox((sources, stages) => {
    writeFileSync(join(sources, "ui", "node_modules"), "not a directory");

    assert.throws(() => stageFrontend(sources, "ui"), /ENOTDIR/);
    assert.deepEqual(readdirSync(stages), []);
  });
});

await test("rejects an unavailable application before allocating a stage", () => {
  withSandbox((sources, stages) => {
    assert.throws(() => stageFrontend(sources, "dashboard"), /dashboard/);
    assert.deepEqual(readdirSync(stages), []);
  });
});

await test("a completed stage transfers cleanup to its caller", () => {
  withSandbox((sources, stages) => {
    const stage = stageFrontend(sources, "ui");

    assert.equal(readdirSync(stages).length, 1);
    assert.deepEqual(readdirSync(stage.path), []);
    stage.cleanup();
    stage.cleanup();
    assert.deepEqual(readdirSync(stages), []);
  });
});

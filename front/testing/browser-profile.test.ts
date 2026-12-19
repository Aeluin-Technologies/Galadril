import assert from "node:assert/strict";
import test from "node:test";
import {
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { CoverageMapData } from "@vitest/istanbul-lib-coverage";
import {
  BrowserCoverage,
  measureScript,
  resolveSource,
} from "./browser-profile.ts";
import { writeLcov } from "./coverage-report.ts";

await test("maps Vue source only when both repository path and bytes agree", () => {
  const panel = {
    path: "front/ui/src/Panel.vue",
    content: "<script>export const value = 1;</script>",
  };
  const identical = { ...panel, path: "front/dashboard/app/Panel.vue" };
  assert.equal(
    resolveSource("../../src/Panel.vue", panel.content, [panel]),
    panel.path,
  );
  assert.equal(
    resolveSource("../../src/Panel.vue", panel.content + "\n", [panel]),
    undefined,
  );
  assert.equal(
    resolveSource("Panel.vue", panel.content, [panel, identical]),
    undefined,
  );
  assert.equal(
    resolveSource("../../vendor/Panel.vue", panel.content, [panel]),
    undefined,
  );
});

const code = "function hit() { return 1; }\nfunction miss() { return 0; }\n";
const vue = "<script setup>\n" + code + "</script>\n";
const url = "http://localhost/_nuxt/chunk.js";
const functions = [
  {
    functionName: "",
    isBlockCoverage: true,
    ranges: [{ startOffset: 0, endOffset: code.length, count: 1 }],
  },
  {
    functionName: "hit",
    isBlockCoverage: true,
    ranges: [{ startOffset: 0, endOffset: code.indexOf("\n"), count: 1 }],
  },
  {
    functionName: "miss",
    isBlockCoverage: false,
    ranges: [
      {
        startOffset: code.indexOf("\n") + 1,
        endOffset: code.length - 1,
        count: 0,
      },
    ],
  },
];

const map = (name: string, content: string, mappings: string) => {
  return {
    version: 3,
    sources: [name],
    sourcesContent: [content],
    names: [],
    mappings,
  };
};

const fixtureLcov = async (
  path: string,
  content: string,
  mappings: string,
  profile: typeof functions,
): Promise<string> => {
  const result = await measureScript(
    { code, url, functions: profile },
    map(path, content, mappings),
    [{ path, content }],
    "/workspace",
  );
  assert.equal(result.status, "measured", JSON.stringify(result));
  const directory = mkdtempSync(join(tmpdir(), "galadril-coverage-test-"));
  try {
    writeLcov(directory, "fixture.dat", "/workspace", [result.data]);
    return readFileSync(join(directory, "fixture.dat"), "utf8");
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
};

await test("emits covered and uncovered functions from the same Chromium script", async () => {
  const path = "front/ui/src/example.ts";
  const lcov = await fixtureLcov(
    path,
    code,
    "AAAA,iBAAiB;AACjB,iBAAiB",
    functions,
  );
  assert.match(lcov, /FNDA:1,hit/);
  assert.match(lcov, /FNDA:0,miss/);
  assert.match(lcov, /DA:1,1/);
  assert.match(lcov, /DA:2,0/);
});

await test("counts actual executable statements in a never loaded emitted module", async () => {
  const path = "front/ui/src/example.ts";
  const lcov = await fixtureLcov(path, code, "AAAA,iBAAiB;AACjB,iBAAiB", []);
  assert.match(lcov, /FNDA:0,hit/);
  assert.match(lcov, /FNDA:0,miss/);
  assert.match(lcov, /DA:1,0/);
  assert.match(lcov, /DA:2,0/);
  assert.match(lcov, /LF:2/);
});

await test("an invalid source map leaves the script non-measured", async () => {
  const path = "front/ui/src/example.ts";
  const result = await measureScript(
    { code, url, functions },
    map(path, code, "AA+//////BA"),
    [{ path, content: code }],
    "/workspace",
  );
  assert.equal(result.status, "missing");
});

await test("rejects malformed source map metadata before remapping", async () => {
  const path = "front/ui/src/example.ts";
  const valid = map(path, code, "AAAA,iBAAiB;AACjB,iBAAiB");
  const malformed: readonly unknown[] = [
    null,
    { ...valid, version: 2 },
    { ...valid, mappings: 3 },
    { ...valid, sourceRoot: 12 },
    { ...valid, sourcesContent: [] },
    { ...valid, names: [1] },
  ];

  for (const sourceMap of malformed) {
    const result = await measureScript(
      { code, url, functions },
      sourceMap,
      [{ path, content: code }],
      "/workspace",
    );
    assert.equal(result.status, "missing");
  }
});

await test("reports unresolved inputs even when another source is measured", async () => {
  const verified = "front/ui/src/verified.ts";
  const unresolved = "front/ui/src/unresolved.ts";
  const hit = code.slice(0, code.indexOf("\n"));
  const miss = code.slice(code.indexOf("\n") + 1);
  const result = await measureScript(
    { code, url, functions },
    {
      version: 3,
      sources: [verified, unresolved],
      sourcesContent: [hit, miss],
      names: [],
      mappings: "AAAA,iBAAiB;ACAjB,iBAAiB",
    },
    [{ path: verified, content: hit }],
    "/workspace",
  );

  assert.equal(result.status, "measured", JSON.stringify(result));
  assert.deepEqual(Object.keys(result.data), [`/workspace/${verified}`]);
  assert.deepEqual(result.unresolvedSourceInputs, [unresolved]);
});

await test("uses the source root to distinguish identical files in separate packages", async () => {
  const ui = "front/ui/src/example.ts";
  const dashboard = "front/dashboard/app/example.ts";
  const result = await measureScript(
    { code, url, functions },
    {
      ...map("example.ts", code, "AAAA,iBAAiB;AACjB,iBAAiB"),
      sourceRoot: "front/ui/src",
    },
    [
      { path: ui, content: code },
      { path: dashboard, content: code },
    ],
    "/workspace",
  );

  assert.equal(result.status, "measured", JSON.stringify(result));
  assert.deepEqual(Object.keys(result.data), [`/workspace/${ui}`]);
  assert.deepEqual(result.unresolvedSourceInputs, []);
});

await test("rejects invalid source-root metadata even when its points look valid", async () => {
  const path = "front/ui/src/example.ts";
  const result = await measureScript(
    { code, url, functions },
    { ...map(path, code, "AAAA,iBAAiB;AACjB,iBAAiB"), sourceRoot: 12 },
    [{ path, content: code }],
    "/workspace",
  );

  assert.equal(result.status, "missing");
});

await test("emits the original Vue path and function lines", async () => {
  const path = "front/ui/src/Panel.vue";
  const lcov = await fixtureLcov(
    path,
    vue,
    "AACA,iBAAiB;AACjB,iBAAiB",
    functions,
  );
  assert.match(lcov, /^SF:front\/ui\/src\/Panel\.vue$/m);
  assert.match(lcov, /^FN:2,hit$/m);
  assert.match(lcov, /^DA:3,0$/m);
  assert.doesNotMatch(lcov, /^DA:1,/m);
});

await test("an invalid Vue template column does not erase valid script points", async () => {
  const path = "front/ui/src/Panel.vue";
  const content = vue + "<template>\n  <div />\n</template>\n";
  const result = await measureScript(
    { code, url, functions },
    map(path, content, "AACA,iBAAiB;AAIuB,iBAAE"),
    [{ path, content }],
    "/workspace",
  );
  assert.equal(result.status, "measured", JSON.stringify(result));
  assert.equal(result.unmappedTemplateSegments, 2);
  const mapped = result.data["/workspace/" + path];
  assert.ok(mapped);
  assert.deepEqual(
    Object.values(mapped.fnMap).map((item) => item.decl.start.line),
    [2],
  );
});

await test("the report distinguishes executed, never loaded and unmeasured chunks", async () => {
  const workspace = mkdtempSync(join(tmpdir(), "galadril-browser-report-"));
  const front = join(workspace, "front");
  const sources = join(front, "ui", "src");
  const assets = join(workspace, "assets");
  const artifacts = join(workspace, "artifacts");
  const origin = "http://localhost";
  const mappings = "AAAA,iBAAiB;AACjB,iBAAiB";
  const requested: string[] = [];

  try {
    mkdirSync(sources, { recursive: true });
    mkdirSync(assets);
    mkdirSync(artifacts);
    for (const name of ["executed", "lazy", "unmeasured"]) {
      writeFileSync(join(sources, `${name}.ts`), code);
      writeFileSync(
        join(assets, `${name}.js`),
        `${code}\n//# sourceMappingURL=${name}.js.map\n`,
      );
      writeFileSync(
        join(assets, `${name}.js.map`),
        JSON.stringify(map(`front/ui/src/${name}.ts`, code, mappings)),
      );
    }

    const readMap = (url: string) => {
      requested.push(url);
      return Promise.resolve({
        ok: () => true,
        status: () => 200,
        text: () =>
          Promise.resolve(
            readFileSync(join(assets, "executed.js.map"), "utf8"),
          ),
      });
    };
    const batch = new BrowserCoverage();
    for (let i = 0; i < 2; i++)
      await batch.observe(
        { get: readMap },
        [
          {
            scriptId: "1",
            url: `${origin}/_nuxt/executed.js`,
            source: readFileSync(join(assets, "executed.js"), "utf8"),
            functions,
          },
          {
            scriptId: "2",
            url: `${origin}/_nuxt/unmeasured.js`,
            source: readFileSync(join(assets, "unmeasured.js"), "utf8"),
            functions: [],
          },
        ],
        {
          origin,
          workspace,
          stagedFront: front,
          directory: artifacts,
          assets,
          diagnostics: artifacts,
        },
      );

    assert.equal(
      readdirSync(artifacts).filter((name) => name.endsWith(".dat")).length,
      2,
    );
    await batch.finish();
    assert.deepEqual(
      requested,
      Array<string>(2).fill(`${origin}/_nuxt/executed.js.map`),
    );
    const files = readdirSync(artifacts);
    const reports = files.filter((file) => file.endsWith(".dat"));
    const diagnostics = files.find((file) => file.endsWith(".json"));
    assert.equal(reports.length, 3);
    assert.ok(diagnostics);

    const lcov = reports
      .map((name) => readFileSync(join(artifacts, name), "utf8"))
      .join("\n");
    assert.equal(lcov.match(/SF:.*lazy\.ts/g)?.length, 1);
    assert.equal(lcov.match(/SF:.*executed\.ts/g)?.length, 2);
    const records = lcov.split("end_of_record");
    const executed = records.find((record) => record.includes("executed.ts"));
    const lazy = records.find((record) => record.includes("lazy.ts"));
    assert.ok(executed);
    assert.ok(lazy);
    assert.match(executed, /^FNDA:1,hit$/m);
    assert.match(lazy, /^FNDA:0,hit$/m);
    assert.match(lazy, /^LF:2$/m);
    assert.doesNotMatch(lcov, /unmeasured\.ts/);
    assert.match(
      readFileSync(join(artifacts, diagnostics), "utf8"),
      /unmeasured\.js.*No Chromium profile data/,
    );
  } finally {
    rmSync(workspace, { recursive: true, force: true });
  }
});

await test("decodes inline source maps and records malformed inline maps", async () => {
  const workspace = mkdtempSync(join(tmpdir(), "galadril-inline-maps-"));
  const front = join(workspace, "front");
  const sources = join(front, "ui", "src");
  const artifacts = join(workspace, "artifacts");
  const origin = "http://localhost";
  const sourceMaps = [
    {
      name: "base64",
      reference: `data:application/json;base64,${Buffer.from(
        JSON.stringify(
          map("front/ui/src/base64.ts", code, "AAAA,iBAAiB;AACjB,iBAAiB"),
        ),
      ).toString("base64")}`,
    },
    {
      name: "encoded",
      reference: `data:application/json,${encodeURIComponent(
        JSON.stringify(
          map("front/ui/src/encoded.ts", code, "AAAA,iBAAiB;AACjB,iBAAiB"),
        ),
      )}`,
    },
    { name: "malformed", reference: "data:application/json" },
  ];

  try {
    mkdirSync(sources, { recursive: true });
    mkdirSync(artifacts);
    for (const { name } of sourceMaps) {
      writeFileSync(join(sources, `${name}.ts`), code);
    }

    const batch = new BrowserCoverage();
    await batch.observe(
      {
        get: () => {
          throw new Error("Inline maps must not request a remote URL");
        },
      },
      sourceMaps.map(({ name, reference }, index) => ({
        scriptId: String(index),
        url: `${origin}/_nuxt/${name}.js`,
        source: `${code}\n//# sourceMappingURL=${reference}\n`,
        functions,
      })),
      {
        origin,
        workspace,
        stagedFront: front,
        directory: artifacts,
        assets: undefined,
        diagnostics: artifacts,
      },
    );
    await batch.finish();

    const files = readdirSync(artifacts);
    const report = files.find((file) => file.endsWith(".dat"));
    const diagnostics = files.find((file) => file.endsWith(".json"));
    assert.ok(report);
    assert.ok(diagnostics);
    const lcov = readFileSync(join(artifacts, report), "utf8");
    assert.match(lcov, /SF:front\/ui\/src\/base64\.ts/);
    assert.match(lcov, /SF:front\/ui\/src\/encoded\.ts/);
    assert.match(
      readFileSync(join(artifacts, diagnostics), "utf8"),
      /malformed\.js.*Invalid inline browser source map/,
    );
  } finally {
    rmSync(workspace, { recursive: true, force: true });
  }
});

await test("LCOV branch identity follows original coordinates across independent reports", () => {
  const path = "/workspace/front/ui/src/shared.ts";
  const directory = mkdtempSync(join(tmpdir(), "galadril-branch-report-"));
  const range = (line: number, start: number, end: number) => ({
    start: { line, column: start },
    end: { line, column: end },
  });
  const branch = (line: number) => ({
    line,
    type: "cond-expr",
    loc: range(line, 0, 18),
    locations: [range(line, 5, 7), range(line, 12, 18)],
  });
  const file = { path, s: {}, f: {}, statementMap: {}, fnMap: {} };
  const first: CoverageMapData = {
    [path]: {
      ...file,
      branchMap: { 0: branch(2), 1: branch(7) },
      b: { 0: [0, 0], 1: [1, 0] },
    },
  };
  const second: CoverageMapData = {
    [path]: { ...file, branchMap: { 0: branch(7) }, b: { 0: [0, 1] } },
  };
  const points = (name: string) =>
    readFileSync(join(directory, name), "utf8")
      .split("\n")
      .filter((line) => line.startsWith("BRDA:7,"))
      .map((line) => line.split(",").slice(0, 3).join(","))
      .sort();

  try {
    writeLcov(directory, "first.dat", "/workspace", [first]);
    writeLcov(directory, "second.dat", "/workspace", [second]);

    assert.equal(points("first.dat").length, 2);
    assert.deepEqual(points("first.dat"), points("second.dat"));
    assert.match(
      readFileSync(join(directory, "first.dat"), "utf8"),
      /^BRDA:7,\d+,0,1$/m,
    );
    assert.match(
      readFileSync(join(directory, "second.dat"), "utf8"),
      /^BRDA:7,\d+,1,1$/m,
    );
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});

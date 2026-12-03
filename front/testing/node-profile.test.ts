import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import {
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";
import { replaceNativeTypeScriptCoverage } from "./node-profile.ts";

const program = [
  "export function choose(flag: boolean): number {",
  "  if (flag) {",
  "    return 11;",
  "  }",
  "  return 22;",
  "}",
  "choose(true);",
  "",
].join("\n");

const withBazelInputs = async (
  run: (workspace: string, directory: string, report: string) => Promise<void>,
): Promise<void> => {
  const root = mkdtempSync(join(tmpdir(), "galadril-node-v8-"));
  const workspace = join(root, "workspace");
  const directory = join(root, "coverage");
  const report = join(directory, "lcov.info");

  try {
    mkdirSync(join(workspace, "front"), { recursive: true });
    mkdirSync(directory);
    writeFileSync(join(workspace, "front", "native.ts"), program);
    writeFileSync(
      report,
      [
        "TN:",
        "SF:front/native.ts",
        "BRDA:2,2,0,0",
        "end_of_record",
        "TN:",
        "SF:front/transformed.ts",
        "DA:1,1",
        "end_of_record",
        "",
      ].join("\n"),
    );

    await run(workspace, directory, report);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
};

await test("replaces only attested native TypeScript records with V8 AST points", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const filename = join(workspace, "front", "native.ts");
    const node = spawnSync(process.execPath, [filename], {
      encoding: "utf8",
      env: { ...process.env, NODE_V8_COVERAGE: directory },
    });
    assert.equal(node.status, 0, node.stderr);

    const diagnostics = await replaceNativeTypeScriptCoverage({
      existingReport,
      directory,
      workspace,
      manifest: ["front/native.ts", "front/transformed.ts"],
    });

    const report = readFileSync(existingReport, "utf8");
    assert.deepEqual(diagnostics, []);
    const branches = report
      .split("\n")
      .filter((line) => line.startsWith("BRDA:2,"));
    assert.equal(branches.length, 2);
    assert.match(branches[0] ?? "", /^BRDA:2,\d{25,},0,1$/);
    assert.match(branches[1] ?? "", /^BRDA:2,\d{25,},1,0$/);
    assert.match(report, /SF:front\/transformed\.ts\nDA:1,1\n/);
    assert.equal(report.match(/^SF:front\/native\.ts$/gm)?.length, 1);
  });
});

await test("rejects malformed V8 ranges for a Bazel-declared source", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const filename = join(workspace, "front", "native.ts");
    const fixture = {
      result: [
        {
          url: pathToFileURL(filename).href,
          functions: [
            {
              functionName: "choose",
              isBlockCoverage: true,
              ranges: [{ startOffset: 50, endOffset: 49, count: 1 }],
            },
          ],
        },
      ],
    };
    writeFileSync(
      join(directory, "coverage-123-456-0.json"),
      JSON.stringify(fixture),
    );

    await assert.rejects(
      replaceNativeTypeScriptCoverage({
        directory,
        existingReport,
        workspace,
        manifest: ["front/native.ts"],
      }),
      /Malformed Node coverage/,
    );
    const report = readFileSync(existingReport, "utf8");
    assert.match(report, /BRDA:2,2,0,0/);
  });
});

await test("preserves Bazel LCOV when AST remapping yields impossible branch counts", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const filename = join(workspace, "front", "native.ts");
    const source = readFileSync(filename, "utf8");
    const condition = source.indexOf("if (flag)");
    const blockStart = source.indexOf("{", condition) + 1;
    const blockEnd = source.indexOf("}", blockStart);
    assert.ok(
      condition >= 0 && blockStart > condition && blockEnd > blockStart,
    );

    writeFileSync(
      join(directory, "coverage-123-456-0.json"),
      JSON.stringify({
        result: [
          {
            url: pathToFileURL(filename).href,
            functions: [
              {
                functionName: "choose",
                isBlockCoverage: true,
                ranges: [
                  { startOffset: 0, endOffset: source.length, count: 1 },
                  { startOffset: blockStart, endOffset: blockEnd, count: 2 },
                ],
              },
            ],
          },
        ],
      }),
    );

    const diagnostics = await replaceNativeTypeScriptCoverage({
      directory,
      existingReport,
      workspace,
      manifest: ["front/native.ts"],
    });

    assert.deepEqual(diagnostics, [
      {
        source: "front/native.ts",
        reason: "AST conversion generated negative branch counts",
      },
    ]);
    assert.match(readFileSync(existingReport, "utf8"), /BRDA:2,2,0,0/);
  });
});

await test("delegates every profile when one run has an unsupported wrapper", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const filename = join(workspace, "front", "native.ts");
    const node = spawnSync(process.execPath, [filename], {
      encoding: "utf8",
      env: { ...process.env, NODE_V8_COVERAGE: directory },
    });
    assert.equal(node.status, 0, node.stderr);

    writeFileSync(
      join(directory, "coverage-999-888-0.json"),
      JSON.stringify({
        result: [
          {
            url: pathToFileURL(filename).href,
            functions: [
              {
                functionName: "choose",
                isBlockCoverage: true,
                ranges: [
                  {
                    startOffset: 0,
                    endOffset: program.length + 50,
                    count: 1,
                  },
                ],
              },
            ],
          },
        ],
      }),
    );

    const before = readFileSync(existingReport, "utf8");
    const diagnostics = await replaceNativeTypeScriptCoverage({
      directory,
      existingReport,
      workspace,
      manifest: ["front/native.ts"],
    });

    assert.deepEqual(diagnostics, [
      {
        source: "front/native.ts",
        reason: "Node V8 offsets do not match a supported TypeScript wrapper",
      },
    ]);
    assert.equal(readFileSync(existingReport, "utf8"), before);
  });
});

await test("retains the first fallback reason across mixed Node profiles", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const url = pathToFileURL(join(workspace, "front", "native.ts")).href;
    writeFileSync(
      join(directory, "coverage-123-456-0.json"),
      JSON.stringify({
        result: [
          {
            url,
            functions: [
              {
                functionName: "choose",
                isBlockCoverage: true,
                ranges: [
                  { startOffset: 0, endOffset: program.length + 50, count: 1 },
                ],
              },
            ],
          },
        ],
      }),
    );
    writeFileSync(
      join(directory, "coverage-123-456-1.json"),
      JSON.stringify({
        result: [{ url, functions: [] }],
        "source-map-cache": { [url]: { url: "native.ts.map" } },
      }),
    );

    const diagnostics = await replaceNativeTypeScriptCoverage({
      directory,
      existingReport,
      workspace,
      manifest: ["front/native.ts"],
    });

    assert.deepEqual(diagnostics, [
      {
        source: "front/native.ts",
        reason: "Node V8 offsets do not match a supported TypeScript wrapper",
      },
    ]);
    assert.match(readFileSync(existingReport, "utf8"), /BRDA:2,2,0,0/);
  });
});

await test("leaves source-mapped profiles to Bazel c8", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const filename = join(workspace, "front", "native.ts");
    const url = pathToFileURL(filename).href;
    const before = readFileSync(existingReport, "utf8");
    writeFileSync(
      join(directory, "coverage-123-456-0.json"),
      JSON.stringify({
        result: [
          {
            url,
            functions: [],
          },
        ],
        "source-map-cache": { [url]: { url: "native.ts.map" } },
      }),
    );

    const diagnostics = await replaceNativeTypeScriptCoverage({
      directory,
      existingReport,
      workspace,
      manifest: ["front/native.ts"],
    });

    assert.deepEqual(diagnostics, []);
    assert.equal(readFileSync(existingReport, "utf8"), before);
  });
});

await test("ignores absent, declaration, non-frontend, and non-TypeScript paths", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    const before = readFileSync(existingReport, "utf8");
    const diagnostics = await replaceNativeTypeScriptCoverage({
      directory,
      existingReport,
      workspace,
      manifest: [
        "front/missing.ts",
        "front/native.d.ts",
        "front/runtime.js",
        "packages/native.ts",
        "front/../native.ts",
      ],
    });

    assert.deepEqual(diagnostics, []);
    assert.equal(readFileSync(existingReport, "utf8"), before);
  });
});

await test("rejects manifest paths that alias the same physical TypeScript source", async () => {
  await withBazelInputs(async (workspace, directory, existingReport) => {
    symlinkSync("native.ts", join(workspace, "front", "alias.ts"));

    await assert.rejects(
      replaceNativeTypeScriptCoverage({
        directory,
        existingReport,
        workspace,
        manifest: ["front/native.ts", "front/alias.ts"],
      }),
      /Ambiguous Bazel source identity for front\/alias\.ts/,
    );
  });
});

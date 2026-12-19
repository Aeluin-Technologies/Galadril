import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { pathToFileURL } from "node:url";
import {
  decodedMappings,
  encodedMappings,
  TraceMap,
  type SourceMapSegment,
} from "@jridgewell/trace-mapping";
import type { CoverageMapData } from "@vitest/istanbul-lib-coverage";
import { parse as parseComponent } from "@vue/compiler-sfc";
import { parse } from "acorn";
import { convert } from "ast-v8-to-istanbul";
import type { Page } from "@playwright/test";
import { writeLcov } from "./coverage-report.ts";

interface Source {
  path: string;
  content: string;
}

interface SourceMap {
  version: 3;
  sourceRoot: string | undefined;
  sources: string[];
  sourcesContent: (string | null)[];
  names: string[];
  mappings: string;
}

type PreparedMap = Omit<SourceMap, "sourceRoot">;

type BrowserProfile = Awaited<ReturnType<Page["coverage"]["stopJSCoverage"]>>;

/** Confirm a logical map path against unique, byte-identical Bazel source inputs. */
export const resolveSource = (
  reference: string,
  content: string,
  candidates: readonly Source[],
): string | undefined => {
  const clean = reference
    .split("?", 1)[0]
    ?.replaceAll("\\", "/")
    .replace(/^(?:\.\.?\/)+/, "");
  if (!clean) return undefined;
  const matching = candidates.filter(
    (source) =>
      source.content === content &&
      (source.path === clean ||
        source.path.endsWith(`/${clean}`) ||
        clean.endsWith(`/${source.path}`)),
  );
  return matching.length === 1 ? matching[0]?.path : undefined;
};

const sourceMap = (raw: unknown): SourceMap => {
  if (!isRecord(raw)) {
    throw new Error("Browser coverage needs a source map object");
  }

  if (raw.version !== 3 || typeof raw.mappings !== "string") {
    throw new Error("Browser coverage needs source map version 3 mappings");
  }
  if (raw.sourceRoot !== undefined && typeof raw.sourceRoot !== "string") {
    throw new Error("Browser source map has an invalid source root");
  }

  const { sources, sourcesContent, names } = raw;
  if (
    !isList(sources, isString) ||
    !isList(sourcesContent, isContent) ||
    sourcesContent.length !== sources.length ||
    !isList(names, isString)
  ) {
    throw new Error(
      "Browser source map has inconsistent source or name tables",
    );
  }

  return {
    version: 3,
    mappings: raw.mappings,
    sources,
    sourcesContent,
    names,
    sourceRoot: raw.sourceRoot,
  };
};

const isRecord = (value: unknown): value is Record<string, unknown> => {
  return typeof value === "object" && value !== null && !Array.isArray(value);
};

const isList = <T>(
  value: unknown,
  accept: (item: unknown) => item is T,
): value is T[] => {
  return Array.isArray(value) && value.every(accept);
};

const isString = (value: unknown): value is string => {
  return typeof value === "string";
};

const isContent = (value: unknown): value is string | null => {
  return value === null || isString(value);
};

const repositorySources = (root: string): Source[] => {
  const sources: Source[] = [];
  const pending = [join(root, "ui"), join(root, "dashboard")].filter((path) =>
    existsSync(path),
  );
  for (const directory of pending) {
    // rules_js resolves symlink Dirents relative to the non-recursive read root.
    for (const entry of readdirSync(directory, { withFileTypes: true })) {
      if (["node_modules", ".nuxt", ".output", ".git"].includes(entry.name))
        continue;

      const full = join(directory, entry.name);
      if (entry.isDirectory()) {
        pending.push(full);
      } else if (
        /\.(?:[cm]?ts|tsx|vue)$/.test(entry.name) &&
        !entry.name.endsWith(".d.ts") &&
        (entry.isFile() || entry.isSymbolicLink())
      ) {
        sources.push({
          path: `front/${relative(root, full)}`,
          content: readFileSync(full, "utf8"),
        });
      }
    }
  }
  return sources;
};

const sourceMapReference = (source: string): string | undefined => {
  return Array.from(source.matchAll(/^\/\/[#@]\s*sourceMappingURL=(\S+)/gm)).at(
    -1,
  )?.[1];
};

const inlineMap = (reference: string): unknown => {
  const separator = reference.indexOf(",");
  if (separator < 0) throw new Error("Invalid inline browser source map");
  const payload = reference.slice(separator + 1);
  const text = reference.slice(0, separator).endsWith(";base64")
    ? Buffer.from(payload, "base64").toString("utf8")
    : decodeURIComponent(payload);
  return JSON.parse(text);
};

type SourceMapResponse = Pick<
  Awaited<ReturnType<Page["request"]["get"]>>,
  "ok" | "status" | "text"
>;

interface SourceMapClient {
  get(url: string): Promise<SourceMapResponse>;
}

const loadMap = async (
  client: SourceMapClient,
  scriptURL: URL,
  reference: string,
): Promise<unknown> => {
  if (reference.startsWith("data:application/json"))
    return inlineMap(reference);
  const url = new URL(reference, scriptURL);
  if (url.origin !== scriptURL.origin)
    throw new Error("Cross-origin source map in a first-party browser test");
  const response = await client.get(url.href);
  if (!response.ok())
    throw new Error(`Browser source map returned HTTP ${response.status()}`);
  return JSON.parse(await response.text());
};

interface Script {
  code: string;
  url: string;
  functions: BrowserProfile[number]["functions"];
}

type Measurement =
  | {
      status: "measured";
      data: CoverageMapData;
      unmappedTemplateSegments: number;
      unresolvedSourceInputs: readonly string[];
    }
  | { status: "missing"; reason: string }
  | { status: "external" };

const splitLines = (text: string): string[] => {
  return text.split(/\r\n|[\n\r\u2028\u2029]/);
};

interface OriginalSource {
  path: string;
  content: string;
  lines: readonly string[];
}

type VueDescriptors = Map<
  string,
  ReturnType<typeof parseComponent>["descriptor"]
>;

const insideVueTemplate = (
  source: OriginalSource,
  line: number,
  descriptors: VueDescriptors,
): boolean => {
  if (!source.path.endsWith(".vue")) return false;

  let descriptor = descriptors.get(source.path);
  if (!descriptor) {
    const parsed = parseComponent(source.content, { filename: source.path });
    if (parsed.errors.length)
      throw new Error("Invalid Vue source in browser map");
    descriptor = parsed.descriptor;
    descriptors.set(source.path, descriptor);
  }

  const template = descriptor.template?.loc;
  if (!template || line < template.start.line || line > template.end.line) {
    return false;
  }

  return ![descriptor.script, descriptor.scriptSetup].some(
    (script) =>
      script && script.loc.start.line <= line && line <= script.loc.end.line,
  );
};

const checkOriginalPosition = (
  original: OriginalSource,
  line: number,
  offset: number,
  descriptors: VueDescriptors,
): boolean => {
  const text = original.lines[line];
  if (text === undefined || offset < 0) {
    throw new Error("Browser source map points outside original code");
  }
  if (offset <= text.length) return true;

  // Vue can emit out-of-line columns for multiline template expressions.
  // Their segments lose attribution without invalidating nearby script points.
  if (insideVueTemplate(original, line + 1, descriptors)) return false;
  throw new Error("Browser source map points outside original code");
};

const originalSegment = (
  segment: SourceMapSegment,
  map: PreparedMap,
  originals: readonly (OriginalSource | undefined)[],
  descriptors: VueDescriptors,
): SourceMapSegment => {
  const [column, source, line, offset, name] = segment;
  if (source === undefined) return segment;
  if (line === undefined || offset === undefined) {
    throw new Error("Browser source map has an incomplete segment");
  }
  if (
    map.sources[source] === undefined ||
    (name !== undefined && map.names[name] === undefined)
  ) {
    throw new Error("Browser source map references an unknown source or name");
  }

  const original = originals[source];
  if (!original || checkOriginalPosition(original, line, offset, descriptors)) {
    return segment;
  }
  return [column];
};

const checkMappings = (
  map: PreparedMap,
  code: string,
  verified: ReadonlySet<string>,
): number => {
  if (!map.mappings || !/^[A-Za-z0-9+/,;]+$/.test(map.mappings)) {
    throw new Error("Browser source map has no valid mappings");
  }

  const generated = splitLines(code);
  const originals = map.sources.map((path, index) => {
    const content = map.sourcesContent[index];
    return content == null || !verified.has(path)
      ? undefined
      : { path, content, lines: splitLines(content) };
  });
  const descriptors: VueDescriptors = new Map();
  let unmapped = 0;

  const mappings = decodedMappings(new TraceMap(map)).map((segments, index) =>
    segments.map((segment) => {
      const [column] = segment;
      const row = generated[index];
      if (row === undefined || column < 0 || column > row.length) {
        throw new Error("Browser source map points outside generated code");
      }

      const checked = originalSegment(segment, map, originals, descriptors);
      if (checked !== segment) unmapped++;
      return checked;
    }),
  );
  if (unmapped) {
    map.mappings = encodedMappings(new TraceMap({ ...map, mappings }));
  }
  return unmapped;
};

interface MappedSources {
  map: PreparedMap;
  verified: ReadonlySet<string>;
  unresolved: readonly string[];
}

const identifyOriginalSources = (
  original: SourceMap,
  sourceInputs: readonly Source[],
  workspace: string,
): MappedSources => {
  const { sourceRoot, ...map } = original;
  const references = sourceRoot
    ? new TraceMap(original).resolvedSources
    : map.sources;
  const verified = new Set<string>();
  const unresolved = new Set<string>();

  const sources = map.sources.map((name, index) => {
    const reference = references[index] ?? name;
    const content = map.sourcesContent[index];
    const canonical =
      content == null
        ? undefined
        : resolveSource(reference, content, sourceInputs);
    if (canonical) {
      const path = join(workspace, canonical);
      verified.add(path);
      return path;
    }

    if (
      !reference.includes("/node_modules/") &&
      /\.(?:[cm]?ts|tsx|vue)(?:\?|$)/.test(reference)
    ) {
      unresolved.add(reference);
    }
    return reference;
  });

  // Verified paths are already canonical. Applying sourceRoot again would
  // resolve them against the producer's directory a second time.
  return { map: { ...map, sources }, verified, unresolved: [...unresolved] };
};

/** Measure transformed code only after establishing its original Bazel source identity. */
export const measureScript = async (
  script: Script,
  rawMap: unknown,
  sourceInputs: readonly Source[],
  workspace: string,
): Promise<Measurement> => {
  try {
    const { map, verified, unresolved } = identifyOriginalSources(
      sourceMap(rawMap),
      sourceInputs,
      workspace,
    );
    if (verified.size === 0)
      return unresolved.length
        ? {
            status: "missing",
            reason: "Source bytes or paths differ from Bazel inputs",
          }
        : { status: "external" };

    const unmappedTemplateSegments = checkMappings(map, script.code, verified);
    const ast = parse(script.code, {
      ecmaVersion: "latest",
      sourceType: "module",
      locations: true,
      ranges: true,
    });
    const data = await convert<typeof ast, typeof ast>({
      ast,
      code: script.code,
      sourceMap: map,
      coverage: {
        url: pathToFileURL(join(workspace, new URL(script.url).pathname)).href,
        functions: script.functions,
      },
    });
    const trusted = Object.fromEntries(
      Object.entries(data).filter(([path]) => verified.has(path)),
    );
    if (
      !Object.values(trusted).some(
        (file) =>
          Object.keys(file.statementMap).length ||
          Object.keys(file.fnMap).length,
      )
    )
      return { status: "missing", reason: "No executable points remapped" };

    return {
      status: "measured",
      data: trusted,
      unmappedTemplateSegments,
      unresolvedSourceInputs: unresolved,
    };
  } catch (error: unknown) {
    return {
      status: "missing",
      reason:
        error instanceof Error
          ? error.message
          : "Invalid browser instrumentation",
    };
  }
};

interface BrowserProfileOutput {
  origin: string;
  workspace: string;
  stagedFront: string;
  directory: string;
  assets: string | undefined;
  diagnostics: string;
}

interface CoverageDiagnostic {
  script: string;
  source?: string;
  reason: string;
}

interface Collection {
  sourceInputs: readonly Source[];
  workspace: string;
  reports: CoverageMapData[];
  failures: CoverageDiagnostic[];
}

const recordMeasurement = (
  collection: Collection,
  script: string,
  measurement: Measurement,
): void => {
  if (measurement.status === "external") return;
  if (measurement.status === "missing") {
    collection.failures.push({ script, reason: measurement.reason });
    return;
  }

  collection.reports.push(measurement.data);
  for (const source of measurement.unresolvedSourceInputs) {
    collection.failures.push({
      script,
      source,
      reason: "Source bytes or paths differ from Bazel inputs",
    });
  }
  if (measurement.unmappedTemplateSegments) {
    collection.failures.push({
      script,
      reason: `${measurement.unmappedTemplateSegments} invalid Vue template map segments left unmeasured`,
    });
  }
};

const collectScript = async (
  collection: Collection,
  script: Script,
  readMap: () => unknown,
): Promise<void> => {
  try {
    const measurement = await measureScript(
      script,
      await readMap(),
      collection.sourceInputs,
      collection.workspace,
    );
    recordMeasurement(collection, script.url, measurement);
  } catch (error: unknown) {
    collection.failures.push({ script: script.url, reason: String(error) });
  }
};

const collectObservedScripts = async (
  collection: Collection,
  client: SourceMapClient,
  profile: BrowserProfile,
  origin: string,
): Promise<Set<string>> => {
  const observed = new Set<string>();
  for (const script of profile) {
    if (!script.url.startsWith(`${origin}/`)) continue;
    const url = new URL(script.url);
    observed.add(url.pathname);

    if (!script.source || !script.functions.length) {
      collection.failures.push({
        script: url.pathname,
        reason: "No Chromium profile data",
      });
      continue;
    }
    const reference = sourceMapReference(script.source);
    if (!reference) {
      collection.failures.push({
        script: url.pathname,
        reason: "No browser source map",
      });
      continue;
    }

    await collectScript(
      collection,
      { code: script.source, url: script.url, functions: script.functions },
      () => loadMap(client, url, reference),
    );
  }

  return observed;
};

const emittedSourceMap = (
  assets: string,
  file: string,
  code: string,
): unknown => {
  const reference = sourceMapReference(code);
  if (!reference) throw new Error("No source map for emitted chunk");
  if (reference.startsWith("data:application/json"))
    return inlineMap(reference);
  if (reference !== `${file}.map`)
    throw new Error("Unexpected emitted source map path");

  return JSON.parse(readFileSync(join(assets, reference), "utf8"));
};

const collectNeverLoadedScripts = async (
  collection: Collection,
  observed: ReadonlySet<string>,
  origin: string,
  assets: string | undefined,
): Promise<void> => {
  // Empty V8 ranges establish zero only for actual emitted code from a profiled build.
  if (!assets || !existsSync(assets)) return;

  for (const file of readdirSync(assets).sort()) {
    if (!file.endsWith(".js")) continue;
    const path = `/_nuxt/${file}`;
    if (observed.has(path)) continue;

    const code = readFileSync(join(assets, file), "utf8");
    await collectScript(
      collection,
      { code, url: new URL(path, origin).href, functions: [] },
      () => emittedSourceMap(assets, file, code),
    );
  }
};

const flush = (collection: Collection, output: BrowserProfileOutput): void => {
  const { failures, reports, workspace } = collection;
  const id = randomUUID();
  if (failures.length)
    writeFileSync(
      join(output.diagnostics, `browser-coverage-${id}.json`),
      JSON.stringify(failures),
    );
  if (reports.length)
    writeLcov(output.directory, `browser-${id}.dat`, workspace, reports);
};

/** One worker serves one immutable staged build. Keep only source identity and observed paths between pages. */
export class BrowserCoverage {
  private output?: BrowserProfileOutput;
  private inputs: readonly Source[] = [];
  private readonly observed = new Set<string>();
  private measured = false;

  /** Flush each page immediately while its request context can still resolve source maps. */
  async observe(
    client: SourceMapClient,
    profile: BrowserProfile,
    output: BrowserProfileOutput,
  ): Promise<void> {
    if (!this.output) {
      this.output = output;
      this.inputs = repositorySources(output.stagedFront);
    } else if (
      this.output.workspace !== output.workspace ||
      this.output.assets !== output.assets ||
      this.output.origin !== output.origin ||
      this.output.stagedFront !== output.stagedFront ||
      this.output.directory !== output.directory
    ) {
      throw new Error("Cannot combine different browser coverage builds");
    }
    const collection: Collection = {
      sourceInputs: this.inputs,
      workspace: output.workspace,
      reports: [],
      failures: [],
    };
    for (const path of await collectObservedScripts(
      collection,
      client,
      profile,
      output.origin,
    ))
      this.observed.add(path);
    if (collection.reports.length) this.measured = true;
    else
      collection.failures.push({
        script: output.origin,
        reason: "No first-party Chromium coverage measurements",
      });
    flush(collection, output);
  }

  /** Map the unvisited chunks once. A loaded script without a usable profile stays unmeasured. */
  async finish(): Promise<void> {
    const output = this.output;
    if (!output || !this.measured) return;
    const collection: Collection = {
      sourceInputs: this.inputs,
      workspace: output.workspace,
      reports: [],
      failures: [],
    };
    await collectNeverLoadedScripts(
      collection,
      this.observed,
      output.origin,
      output.assets,
    );
    flush(collection, output);
  }
}

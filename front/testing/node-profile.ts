import {
  existsSync,
  readFileSync,
  readdirSync,
  realpathSync,
  writeFileSync,
} from "node:fs";
import { Module, stripTypeScriptTypes } from "node:module";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { parse } from "acorn";
import { convert, type Options } from "ast-v8-to-istanbul";
import type { CoverageMapData } from "@vitest/istanbul-lib-coverage";
import { writeLcov } from "./coverage-report.ts";

type V8Script = Options["coverage"];
type V8Function = V8Script["functions"][number];
type V8Range = V8Function["ranges"][number];

interface DeclaredSource {
  path: string;
  filename: string;
}

interface Profile {
  scripts: readonly unknown[];
  sourceMaps: Readonly<Record<string, unknown>>;
}

interface NodeCoverageOutput {
  existingReport: string;
  directory: string;
  workspace: string;
  manifest: readonly string[];
}

interface NodeCoverageDiagnostic {
  source: string;
  reason: string;
}

type NativeMeasurement =
  | { status: "measured"; data: CoverageMapData }
  | { status: "fallback"; reason?: string };

interface SourceMeasurements {
  reports: CoverageMapData[];
  delegatedToC8: boolean;
  reason: string | undefined;
}

const commonJsWrapperLength = (
  source: string,
  observedOffset: number,
): number | undefined => {
  const candidates = [source, `\n"use strict";\n${source}`];
  return candidates
    .map((code) => Module.wrap(code).indexOf(source))
    .find((length) => length === observedOffset);
};

const hasNegativeBranchCounts = (data: CoverageMapData): boolean => {
  return Object.values(data).some((file) =>
    Object.values(file.b).some((counts) => counts.some((count) => count < 0)),
  );
};

const isRecord = (value: unknown): value is Record<string, unknown> => {
  return typeof value === "object" && value !== null && !Array.isArray(value);
};

const isCount = (value: unknown): value is number => {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
};

const isRange = (value: unknown): value is V8Range => {
  return (
    isRecord(value) &&
    isCount(value.startOffset) &&
    isCount(value.endOffset) &&
    value.startOffset < value.endOffset &&
    isCount(value.count)
  );
};

const isFunction = (value: unknown): value is V8Function => {
  return (
    isRecord(value) &&
    typeof value.functionName === "string" &&
    typeof value.isBlockCoverage === "boolean" &&
    Array.isArray(value.ranges) &&
    value.ranges.length > 0 &&
    value.ranges.every(isRange)
  );
};

const readProfile = (filename: string): Profile => {
  const raw: unknown = JSON.parse(readFileSync(filename, "utf8"));
  if (!isRecord(raw) || !Array.isArray(raw.result)) {
    throw new Error("Node coverage file has no V8 script records");
  }

  const maps = raw["source-map-cache"];
  return { scripts: raw.result, sourceMaps: isRecord(maps) ? maps : {} };
};

const declaredTypeScript = (
  workspace: string,
  manifest: readonly string[],
): Map<string, DeclaredSource> => {
  const sources = new Map<string, DeclaredSource>();
  for (const path of manifest) {
    if (!isDeclaredTypeScriptSource(path)) continue;

    const filename = join(workspace, path);
    if (!existsSync(filename)) continue;

    for (const absolute of [filename, realpathSync(filename)]) {
      addDeclaredSourceAlias(sources, path, filename, absolute);
    }
  }
  return sources;
};

const isDeclaredTypeScriptSource = (path: string): boolean => {
  return (
    path.startsWith("front/") &&
    /\.(?:ts|mts)$/.test(path) &&
    !/\.d\.(?:ts|mts)$/.test(path) &&
    !path.split("/").includes("..")
  );
};

const addDeclaredSourceAlias = (
  sources: Map<string, DeclaredSource>,
  path: string,
  filename: string,
  absolute: string,
): void => {
  const url = pathToFileURL(absolute).href;
  const existing = sources.get(url);
  if (existing && existing.path !== path) {
    throw new Error(`Ambiguous Bazel source identity for ${path}`);
  }
  sources.set(url, { path, filename });
};

const measureNativeScript = async (
  filename: string,
  functions: V8Script["functions"],
): Promise<NativeMeasurement> => {
  const source = readFileSync(filename, "utf8");
  // Native TS erasure preserves the coordinates V8 reports against the source.
  // Transformed scripts carry a source map and are handled outside this path.
  let code: string;
  try {
    code = stripTypeScriptTypes(source, { mode: "strip" });
  } catch {
    return {
      status: "fallback",
      reason: "Node cannot erase this TypeScript source without transformation",
    };
  }

  // Node extends the anonymous module range with its loader wrapper. Named
  // function ranges retain the source coordinates needed by the AST mapper.
  const sourceFunctions = functions.filter(
    (entry) => entry.functionName !== "",
  );
  const measuredFunctions =
    sourceFunctions.length > 0 ? sourceFunctions : functions;
  const maximumOffset = Math.max(
    ...measuredFunctions.flatMap((entry) =>
      entry.ranges.map((range) => range.endOffset),
    ),
  );
  if (code.length !== source.length) {
    return {
      status: "fallback",
      reason: "Node TypeScript erasure changed source coordinates",
    };
  }

  const observedOffset = maximumOffset - code.length;
  const wrapperLength =
    observedOffset <= 0 ? 0 : commonJsWrapperLength(source, observedOffset);
  if (wrapperLength === undefined) {
    return {
      status: "fallback",
      reason: "Node V8 offsets do not match a supported TypeScript wrapper",
    };
  }

  try {
    const ast = parse(code, {
      ecmaVersion: "latest",
      sourceType: "module",
      locations: true,
      ranges: true,
    });
    const data = await convert<typeof ast, typeof ast>({
      ast,
      code,
      wrapperLength,
      coverage: { url: pathToFileURL(filename).href, functions },
    });
    return hasNegativeBranchCounts(data)
      ? {
          status: "fallback",
          reason: "AST conversion generated negative branch counts",
        }
      : { status: "measured", data };
  } catch {
    return {
      status: "fallback",
      reason: "AST conversion could not map Node coverage to TypeScript",
    };
  }
};

const measureProfileEntry = async (
  candidate: DeclaredSource,
  url: string,
  entry: Record<string, unknown>,
  sourceMaps: Readonly<Record<string, unknown>>,
): Promise<NativeMeasurement | undefined> => {
  if (Object.hasOwn(sourceMaps, url)) {
    return { status: "fallback" };
  }
  if (!Array.isArray(entry.functions) || !entry.functions.every(isFunction)) {
    throw new Error(`Malformed Node coverage for ${candidate.path}`);
  }
  if (entry.functions.length === 0) return undefined;

  const measurement = await measureNativeScript(
    candidate.filename,
    entry.functions,
  );
  if (measurement.status === "fallback") return measurement;
  return Object.keys(measurement.data).length > 0
    ? measurement
    : {
        status: "fallback",
        reason: "AST conversion produced no executable coverage points",
      };
};

const sourceMeasurementsFor = (
  source: string,
  bySource: Map<string, SourceMeasurements>,
): SourceMeasurements => {
  const current = bySource.get(source);
  if (current) return current;

  const created: SourceMeasurements = {
    reports: [],
    delegatedToC8: false,
    reason: undefined,
  };
  bySource.set(source, created);
  return created;
};

const recordProfileMeasurement = (
  source: string,
  measurement: NativeMeasurement | undefined,
  bySource: Map<string, SourceMeasurements>,
): void => {
  if (!measurement) return;

  const current = sourceMeasurementsFor(source, bySource);
  if (measurement.status === "fallback") {
    current.delegatedToC8 = true;
    current.reason ??= measurement.reason;
    return;
  }

  current.reports.push(measurement.data);
};

const collectNativeProfiles = async (
  directory: string,
  declared: Map<string, DeclaredSource>,
): Promise<Map<string, SourceMeasurements>> => {
  const bySource = new Map<string, SourceMeasurements>();
  for (const file of readdirSync(directory).sort()) {
    if (!/^coverage-\d+-\d+-\d+\.json$/.test(file)) continue;

    const profile = readProfile(join(directory, file));
    for (const entry of profile.scripts) {
      if (!isRecord(entry) || typeof entry.url !== "string") continue;

      const candidate = declared.get(entry.url);
      if (!candidate) continue;

      const measurement = await measureProfileEntry(
        candidate,
        entry.url,
        entry,
        profile.sourceMaps,
      );
      recordProfileMeasurement(candidate.path, measurement, bySource);
    }
  }
  return bySource;
};

const profileDiagnostics = (
  bySource: Map<string, SourceMeasurements>,
): NodeCoverageDiagnostic[] => {
  return [...bySource]
    .filter(([, state]) => state.delegatedToC8 && state.reason !== undefined)
    .map(([source, state]) => ({ source, reason: state.reason ?? "" }));
};

const writeNativeMeasurements = (
  existingReport: string,
  directory: string,
  workspace: string,
  bySource: Map<string, SourceMeasurements>,
): void => {
  const reports = [...bySource.values()]
    .filter((state) => !state.delegatedToC8)
    .flatMap((state) => state.reports);
  if (!reports.length) return;

  const converted = new Set(
    [...bySource]
      .filter(([, state]) => !state.delegatedToC8 && state.reports.length > 0)
      .map(([source]) => source),
  );
  const normalizedFile = "node-native-typescript.info";
  writeLcov(directory, normalizedFile, workspace, reports);
  const retained = retainUnconvertedLcov(
    readFileSync(existingReport, "utf8"),
    converted,
  );
  writeFileSync(
    existingReport,
    retained + readFileSync(join(directory, normalizedFile), "utf8"),
  );
};

const retainUnconvertedLcov = (
  report: string,
  converted: ReadonlySet<string>,
): string => {
  return report
    .split(/(?<=end_of_record\n)/)
    .filter((record) => {
      const source = /^SF:(.+)$/m.exec(record)?.[1];
      return source === undefined || !converted.has(source);
    })
    .join("");
};

/**
 * Use the same AST measurements as Chromium for directly executed TypeScript.
 *
 * The Bazel manifest establishes source identity, and V8 establishes which
 * files ran. Existing reports supply evidence for other runtimes and transforms.
 */
export const replaceNativeTypeScriptCoverage = async ({
  existingReport,
  directory,
  workspace,
  manifest,
}: NodeCoverageOutput): Promise<readonly NodeCoverageDiagnostic[]> => {
  const declared = declaredTypeScript(workspace, manifest);
  if (!declared.size) return [];

  const measurements = await collectNativeProfiles(directory, declared);
  writeNativeMeasurements(existingReport, directory, workspace, measurements);
  return profileDiagnostics(measurements);
};

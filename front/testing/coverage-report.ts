import {
  createCoverageMap,
  type BranchMapping,
  type CoverageMapData,
  type FileCoverageData,
  type Range,
} from "@vitest/istanbul-lib-coverage";
import { create, createContext } from "@vitest/istanbul-lib-report";

const branchCoordinates = ({ start, end }: Range): readonly number[] => {
  return [start.line, start.column, end.line, end.column];
};

const originalBranchId = (branch: BranchMapping): string => {
  const identity = JSON.stringify([
    branch.type,
    branchCoordinates(branch.loc),
    ...branch.locations.map(branchCoordinates),
  ]);
  // LCOV uses a decimal block identifier. Encoding the whole identity avoids
  // collisions and keeps remapped positions independent of traversal order.
  return BigInt(`0x${Buffer.from(identity).toString("hex")}`).toString();
};

const stableFileBranches = (file: FileCoverageData): FileCoverageData => {
  const branchMap: FileCoverageData["branchMap"] = {};
  const b: FileCoverageData["b"] = {};

  for (const [index, branch] of Object.entries(file.branchMap)) {
    const counts = file.b[index];
    if (!counts || counts.length !== branch.locations.length) {
      throw new Error(`Incomplete original branch measurement in ${file.path}`);
    }

    const id = originalBranchId(branch);
    if (b[id] !== undefined) {
      throw new Error(`Duplicate original branch identity in ${file.path}`);
    }

    branchMap[id] = branch;
    b[id] = counts;
  }
  return { ...file, branchMap, b };
};

/** Use the Istanbul reporter for the LCOV format consumed by Bazel. */
export const writeLcov = (
  directory: string,
  file: string,
  workspace: string,
  reports: readonly CoverageMapData[],
): void => {
  const coverageMap = createCoverageMap();
  for (const report of reports) coverageMap.merge(report);

  const stable = Object.fromEntries(
    coverageMap
      .files()
      .map((path) => [
        path,
        stableFileBranches(coverageMap.fileCoverageFor(path).toJSON()),
      ]),
  );
  const context = createContext({
    dir: directory,
    coverageMap: createCoverageMap(stable),
  });
  create("lcovonly", { file, projectRoot: workspace }).execute(context);
};

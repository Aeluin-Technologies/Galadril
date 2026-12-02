import {
  cpSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  rmSync,
  statSync,
  symlinkSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";

type FrontendApplication = "ui" | "dashboard";

interface FrontendStage {
  path: string;
  cleanup: () => void;
}

const applications: readonly FrontendApplication[] = ["ui", "dashboard"];
const generated = new Set(["node_modules", ".nuxt", ".output", ".git"]);

/**
 * Isolate Nuxt state so runtime transforms and type checks see the same workspace.
 *
 * @param sourceRoot - Frontend tree containing sources and linked dependencies.
 * @param application - Selects the consumer while preserving its shared UI sibling.
 * @returns The staged consumer path and an idempotent cleanup callback.
 * @throws If the consumer directory is missing or staging cannot complete.
 */
export const stageFrontend = (
  sourceRoot: string,
  application: FrontendApplication,
): FrontendStage => {
  if (
    !statSync(join(sourceRoot, application), {
      throwIfNoEntry: false,
    })?.isDirectory()
  ) {
    throw new Error(`Missing frontend application directory: ${application}`);
  }

  const root = mkdtempSync(
    join(process.env.TEST_TMPDIR ?? tmpdir(), "galadril-front-"),
  );
  const cleanup = () => rmSync(root, { recursive: true, force: true });

  try {
    copyWorkspaceSources(sourceRoot, root);
    linkRuntimeModules(sourceRoot, root, application);

    return { path: join(root, application), cleanup };
  } catch (error: unknown) {
    try {
      cleanup();
    } catch (cleanupError: unknown) {
      throw new AggregateError(
        [error, cleanupError],
        "Frontend staging cleanup failed",
      );
    }

    throw error;
  }
};

const copyWorkspaceSources = (sourceRoot: string, stage: string): void => {
  for (const name of ["testing", "tsconfig.tools.json"]) {
    const source = join(sourceRoot, name);
    if (existsSync(source)) {
      cpSync(source, join(stage, name), { recursive: true, dereference: true });
    }
  }

  for (const application of applications) {
    const source = join(sourceRoot, application);
    if (!existsSync(source)) continue;

    const target = join(stage, application);
    mkdirSync(target, { recursive: true });
    cpSync(source, target, {
      recursive: true,
      dereference: true,
      filter: (path) => !generated.has(basename(path)),
    });

    const dependencies = join(source, "node_modules");
    if (existsSync(dependencies)) {
      linkApplicationModules(dependencies, join(target, "node_modules"), stage);
    }
  }
};

const linkApplicationModules = (
  source: string,
  target: string,
  stage: string,
): void => {
  mkdirSync(target);
  for (const dependency of readdirSync(source)) {
    const destination = join(target, dependency);
    if (dependency === "@galadril") {
      mkdirSync(destination);
      symlinkSync(join(stage, "ui"), join(destination, "ui"), "dir");
    } else {
      symlinkSync(join(source, dependency), destination, "dir");
    }
  }
};

const linkRuntimeModules = (
  sourceRoot: string,
  stage: string,
  application: FrontendApplication,
): void => {
  // Nuxt development transforms inject the application's runtime imports into
  // shared components. Keep those imports visible without writing into runfiles.
  const hostModules = join(stage, application, "node_modules");
  const modules = join(stage, "node_modules");
  mkdirSync(modules);

  for (const dependencies of [join(sourceRoot, "node_modules"), hostModules]) {
    if (!existsSync(dependencies)) continue;

    for (const name of readdirSync(dependencies)) {
      if (name.startsWith(".")) continue;

      const source = join(dependencies, name);
      const target = join(modules, name);
      if (name.startsWith("@")) {
        mkdirSync(target, { recursive: true });
        for (const member of readdirSync(source)) {
          const scopedTarget = join(target, member);
          if (!existsSync(scopedTarget)) {
            symlinkSync(join(source, member), scopedTarget, "dir");
          }
        }
      } else if (!existsSync(target)) {
        symlinkSync(source, target, "dir");
      }
    }
  }
};

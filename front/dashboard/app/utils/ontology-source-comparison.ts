import { diffArrays } from "diff";
import type { GolSourceFile } from "../types/ontology";

interface SourceLine {
  number: number;
  text: string;
  change: "unchanged" | "added" | "removed";
  hasNewline: boolean;
}

interface ComparedFile {
  path: string;
  latest: GolSourceFile | undefined;
  draft: GolSourceFile | undefined;
  lines?: { latest: SourceLine[]; draft: SourceLine[] };
}

const sourceLines = (source: string) => source.match(/[^\n]*\n|[^\n]+$/g) ?? [];

const MAX_HIGHLIGHTED_LINES = 4000;
const COMPARISON_BUDGET_MS = 60;

/** Compare the saved revision with the draft using exact line tokens. */
export const compareSources = (
  latest: readonly GolSourceFile[],
  draft: readonly GolSourceFile[],
): ComparedFile[] => {
  const saved = new Map(latest.map((file) => [file.path, file]));
  const local = new Map(draft.map((file) => [file.path, file]));
  const paths = new Set([...saved.keys(), ...local.keys()]);
  const deadline = Date.now() + COMPARISON_BUDGET_MS;
  let availableLines = MAX_HIGHLIGHTED_LINES;

  return [...paths].map((path) => {
    const file = { path, latest: saved.get(path), draft: local.get(path) };
    if (availableLines <= 0 || Date.now() >= deadline) return file;

    const before = sourceLines(file.latest?.text ?? "");
    const after = sourceLines(file.draft?.text ?? "");
    availableLines -= before.length + after.length;
    if (availableLines < 0 || Date.now() >= deadline) return file;

    const changes = diffArrays(before, after, {
      maxEditLength: 1000,
      timeout: deadline - Date.now(),
    });
    if (!changes) return file;

    const lines: NonNullable<ComparedFile["lines"]> = { latest: [], draft: [] };
    for (const change of changes) {
      for (const source of change.value) {
        const hasNewline = source.endsWith("\n");
        const text = source.replace(/\r?\n$/, "");
        if (!change.added)
          lines.latest.push({
            number: lines.latest.length + 1,
            change: change.removed ? "removed" : "unchanged",
            text,
            hasNewline,
          });
        if (!change.removed)
          lines.draft.push({
            number: lines.draft.length + 1,
            change: change.added ? "added" : "unchanged",
            text,
            hasNewline,
          });
      }
    }
    return { ...file, lines };
  });
};

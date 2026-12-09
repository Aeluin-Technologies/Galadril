import type { StepKind } from "./pipeline";

/** Categorical canvas roles resolved by the active Studio theme. */
export const pipelinePalette = {
  input: { color: "var(--ui-graph-input)", label: "pipeline.chrome.inputs" },
  processing: {
    color: "var(--ui-graph-process)",
    label: "pipeline.chrome.processing",
  },
  control: {
    color: "var(--ui-graph-decision)",
    label: "pipeline.chrome.control",
  },
  output: { color: "var(--ui-graph-output)", label: "pipeline.chrome.outputs" },
} as const;
export const nodeCategory = (kind: StepKind): keyof typeof pipelinePalette => {
  if (kind === "source") return "input";
  if (kind === "route" || kind === "filter" || kind === "forward")
    return "control";
  if (kind === "sink" || kind === "pipeline") return "output";
  return "processing";
};

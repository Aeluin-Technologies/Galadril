import type { Node } from "@vue-flow/core";
import type { NodeConfig, StepKind } from "../utils/pipeline";

/** Presentation data for an authored pipeline block. */
export interface EditorNodeData extends Record<string, unknown> {
  stepType: StepKind;
  config: NodeConfig;
  title?: string;
}

export type EditorNode = Node<EditorNodeData> & { data: EditorNodeData };

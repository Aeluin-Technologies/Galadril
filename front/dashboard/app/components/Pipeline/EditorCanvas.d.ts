/** Viewport and selection actions available to the containing editor. */
export interface EditorCanvasHandle {
  /** Fits the authored graph at no more than its natural scale. */
  fitGraph(): void;

  /** Selects a block and optionally fits it in the current viewport. */
  revealNode(nodeId: string, fit?: boolean): void;

  selectAll(): void;

  /** Captures the selected IDs before the editor applies a graph mutation. */
  selection(): { nodeIds: ReadonlySet<string>; edgeIds: ReadonlySet<string> };
}

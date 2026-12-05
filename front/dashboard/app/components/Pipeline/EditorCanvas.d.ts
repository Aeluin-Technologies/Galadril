/** Viewport and selection actions available to the containing editor. */
export interface EditorCanvasHandle {
  /** Fits the authored graph at no more than its natural scale. */
  fitGraph(): void;

  /** Selects a block and fits it after the inspector changes the available space. */
  revealNode(nodeId: string): void;

  selectAll(): void;

  /** Captures the selected IDs before the editor applies a graph mutation. */
  selection(): { nodeIds: ReadonlySet<string>; edgeIds: ReadonlySet<string> };
}

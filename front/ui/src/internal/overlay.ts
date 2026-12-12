/** Preserve both native modal focus and the palette of local theme surfaces. */
export const overlayTarget = (
  anchor: HTMLElement | null,
): HTMLElement | undefined => {
  const container = anchor?.closest(
    "dialog, cds-modal-body, .studio-extension-surface",
  );
  return container && container instanceof HTMLElement ? container : undefined;
};

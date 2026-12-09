import type { Ref } from "vue";

/** Resolves the active Carbon layer and palette for renderers that cannot use CSS variables. */
export const useCanvasTheme = (host: Ref<HTMLElement | null>) => {
  const resolved = shallowRef<ReturnType<typeof readTheme>>();
  let observer: MutationObserver | undefined;

  const refresh = () => {
    if (host.value) resolved.value = readTheme(host.value);
  };

  const start = () => {
    if (observer) return;
    refresh();
    observer = new MutationObserver(refresh);
    observer.observe(document.documentElement, {
      attributeFilter: ["data-ui-theme", "style"],
    });
  };

  const stop = () => {
    observer?.disconnect();
    observer = undefined;
  };

  onMounted(start);
  onActivated(start);
  onDeactivated(stop);
  onBeforeUnmount(stop);

  return readonly(resolved);
};

const readTheme = (host: HTMLElement) => {
  const style = getComputedStyle(host);
  const token = (name: string) => style.getPropertyValue(name).trim();
  return {
    font: token("--ui-font-sans"),
    surface: token("--ui-layer"),
    mutedSurface: token("--ui-surface-muted"),
    border: token("--ui-layer-border"),
    strongBorder: token("--ui-border-control"),
    text: token("--cds-text-primary"),
    mutedText: token("--cds-text-secondary"),
    accent: token("--ui-primary-foreground"),
    selected: token("--ui-primary-subtle"),
    danger: token("--ui-danger"),
    warning: token("--ui-warning"),
    success: token("--ui-success"),
    categories: Array.from({ length: 14 }, (_, index) =>
      token(`--ui-chart-color-${index + 1}`),
    ),
  };
};

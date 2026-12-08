import type { Locator } from "@playwright/test";

type ColorProperty =
  | "background-color"
  | "border-bottom-color"
  | "border-top-color"
  | "color"
  | "outline-color"
  | "fill";

/** Read CSS colors as sRGB pixels so equivalent CSS serializations compare equally. */
const readColors = (
  elements: Element[],
  source:
    { property: ColorProperty; pseudo?: "::before" } | { token: `--${string}` },
) => {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context)
    throw new Error("Cannot normalize CSS colors without a canvas.");

  return elements.map((element) => {
    const styles = getComputedStyle(
      element,
      "property" in source ? source.pseudo : undefined,
    );
    const property = "token" in source ? source.token : source.property;
    const value = styles.getPropertyValue(property).trim();
    if (property === "fill" && value === "none") return value;
    if (!CSS.supports("color", value))
      throw new Error(
        `Expected a CSS color for ${property}, received '${value}'.`,
      );
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = value;
    context.fillRect(0, 0, 1, 1);
    return Array.from(context.getImageData(0, 0, 1, 1).data).join(",");
  });
};

/** Match rendered colors, including paint on SVG elements. */
export const readCssColors = (
  locator: Locator,
  property: ColorProperty,
  pseudo?: "::before",
) => locator.evaluateAll(readColors, { property, pseudo });

/** Resolve a semantic token in the element's active theme and layer. */
export const readThemeColor = async (
  locator: Locator,
  token: `--${string}`,
) => {
  await locator.waitFor({ state: "attached" });
  const [color] = await locator.evaluateAll(readColors, { token });
  if (!color) throw new Error(`Cannot resolve ${token} without a theme scope.`);
  return color;
};

import { useState } from "#app";
import type { PluginId } from "./catalog";

/** Keep optional suggestions scoped to the current in-memory demo session. */
export const usePluginSuggestions = () =>
  useState<Partial<Record<PluginId, boolean>>>(
    "demo-plugin-suggestions",
    () => ({}),
  );

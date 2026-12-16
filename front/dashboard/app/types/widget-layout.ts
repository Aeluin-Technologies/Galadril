import type { Component } from "vue";

/** An alert row keeps its supplied display status and observation time. */
export interface WidgetAlert {
  id: string | number;
  title: string;
  time?: string;
  meta?: string;
  status?: string;
}

/** An object row identifies a named record in the preview. */
export interface WidgetObject {
  id: string | number;
  name: string;
  icon?: Component;
}

/** Dashboard export data includes presentation options and an in-memory icon. */
export interface WidgetConfig {
  pipelineId?: string;
  stepId?: string;
  runId?: string;
  title?: string;
  value?: string;
  trend?: string;
  icon?: Component;
  data?: number[];
  categories?: string[];
  alerts?: WidgetAlert[];
  items?: WidgetObject[];
}

export interface WidgetLayout {
  x: number;
  y: number;
  w: number;
  h: number;
  i: string;
  type: string;
  config: WidgetConfig;
}

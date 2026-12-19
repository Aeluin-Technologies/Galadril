import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AnalyticsEngine,
  parseDefinition,
  parseSnapshot,
} from "../app/utils/analytics/index.ts";
import { required } from "./support.ts";

test("bounded pivot materialization and repeated reads report latency on equivalent results", () => {
  const definition = parseDefinition({
    version: 1,
    title: "Latency",
    sources: [
      {
        id: "s",
        grain: "event",
        label: "Events",
        input: {
          kind: "pipeline",
          pipeline: "benchmark",
          step: "projection",
          run: "fixed",
          fields: ["region", "site", "tick", "value"],
        },
      },
    ],
    fields: ["region", "site", "tick", "value"].map((id) => ({
      id,
      label: id,
      source: "s",
      kind: id === "value" ? "decimal" : id === "tick" ? "timestamp" : "text",
    })),
    measures: ["sum", "median", "mean", "distinct"].map((op) => ({
      id: op,
      label: op,
      field: "value",
      source: "s",
      op,
    })),
    widgets: [
      {
        id: "report",
        kind: "pivot",
        title: "Report",
        rows: ["region", "site"],
        columns: ["tick"],
        measures: ["sum", "median", "mean", "distinct"],
      },
    ],
  });
  const widget = required(definition.widgets[0]);
  const rows = Array.from({ length: 512 }, (_, index) => ({
    region: String(index % 8),
    site: String(index % 64),
    tick: String(Math.floor(index / 64)),
    value: String(index) + ".25",
  }));
  const raw = JSON.stringify({
    snapshot: "s",
    sources: {
      s: {
        snapshot: "pin",
        symbol: "Bench",
        revision: "r",
        generation: "1",
        types: {
          region: "String",
          site: "String",
          tick: "I64",
          value: "F64",
        },
        ids: rows.map(() => "X"),
        rows,
      },
    },
  });
  const cold: number[] = [],
    warm: number[] = [],
    decode: number[] = [];
  const engine = new AnalyticsEngine();
  let startRss = 0;
  let measuredAt = 0;
  for (let i = 0; i < 53; i++) {
    if (i === 3) {
      startRss = process.memoryUsage.rss();
      measuredAt = performance.now();
    }
    const start = performance.now();
    const snapshot = parseSnapshot(raw, definition);
    const query = performance.now();
    const result = engine.query(snapshot, definition, widget);
    const end = performance.now();
    const again = engine.query(snapshot, definition, widget);
    const cached = performance.now();
    assert.equal(again, result);
    assert.equal(
      result.cells.find(
        (c) => c.measure === "sum" && c.row === "[]" && c.column === "[]",
      )?.value,
      "130944",
    );
    assert.equal(result.cells.length, 73 * 9 * 4);
    if (i >= 3) {
      cold.push(end - query);
      warm.push(cached - end);
      decode.push(query - start);
    }
  }
  const elapsed = performance.now() - measuredAt;
  const summary = (samples: number[]) => {
    samples.sort((a, b) => a - b);
    const percentile = (q: number) =>
      samples[Math.ceil(samples.length * q) - 1];
    return {
      n: samples.length,
      mean: samples.reduce((a, b) => a + b, 0) / samples.length,
      p50: percentile(0.5),
      p95: percentile(0.95),
      p99: percentile(0.99),
    };
  };
  console.log(
    JSON.stringify({
      runtime: process.version,
      platform: process.platform,
      architecture: process.arch,
      afterWarmupRssBytes: startRss,
      finalRssBytes: process.memoryUsage.rss(),
      processPeakRssKiB: process.resourceUsage().maxRSS,
      iterationsPerSecond: (1000 * cold.length) / elapsed,
      payloadBytes: Buffer.byteLength(raw),
      rows: rows.length,
      cells: 73 * 9 * 4,
      unit: "ms",
      decode: summary(decode),
      cold: summary(cold),
      warm: summary(warm),
    }),
  );
});

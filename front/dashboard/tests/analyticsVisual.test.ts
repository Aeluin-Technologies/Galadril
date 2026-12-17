import assert from "node:assert/strict";
import { test } from "node:test";
import type { PivotCell, Measure } from "../app/utils/analytics/index.ts";
import {
  bandFor,
  cellIndex,
  brushFilter,
  levelText,
  plotData,
  chartNumber,
  coordinates,
  brushRange,
  plottedMember,
  visiblePage,
} from "../app/utils/analyticsVisual.ts";

test("chart values never replace missing readings or overflow into zero", () => {
  assert.equal(chartNumber("0"), 0);
  assert.equal(chartNumber("-1.25"), -1.25);
  for (const entry of [
    false,
    null,
    undefined,
    "",
    " 0",
    "1e-500",
    "1e500",
    "9007199254740993",
    "NaN",
    "0x40",
    "-Infinity",
  ])
    assert.equal(chartNumber(entry), undefined);
});

test("geographic markers require both authorized coordinates in WGS84 bounds", () => {
  assert.deepEqual(coordinates("90", "-180"), [-180, 90]);
  assert.deepEqual(coordinates("0", "0"), [0, 0]);
  for (const [lat, lon] of [
    ["91", "0"],
    ["0", "181"],
    ["0", null],
    [null, "0"],
  ])
    assert.equal(coordinates(lat, lon), undefined);
});

test("chart callbacks cannot inject a member outside the current projection", () => {
  const keys = new Map([["point-0", "authorized"]]);
  assert.equal(
    plottedMember({ componentType: "series", data: { id: "point-0" } }, keys),
    "authorized",
  );
  for (const event of [
    { componentType: "geo", data: { id: "point-0" } },
    { componentType: "series", data: { id: "removed" } },
    null,
    { id: "point-0" },
  ])
    assert.equal(plottedMember(event, keys), undefined);
});

test("reverse drag resolves the same exact range as a keyboard brush", () => {
  const keys = ["-4", "0", "9007199254740993"];
  assert.deepEqual(brushRange(keys, 2, 0), {
    min: "-4",
    max: "9007199254740993",
  });
  assert.deepEqual(brushRange(keys, 1, 1), { min: "0", max: "0" });
  assert.equal(brushRange(keys, 1, 4), undefined);
  assert.equal(brushRange(keys, -1, 0), undefined);
});

test("shrinking a permitted projection clamps the page without losing the last item", () => {
  const data = Array.from({ length: 39 }, (_, i) => i);
  assert.deepEqual(visiblePage(data, 4, 12).items, [36, 37, 38]);
  assert.equal(visiblePage(data, 4, 12).index, 3);
  assert.equal(visiblePage([], 0, 12).index, 0);
});

const reading = (measure: string, value: string | null): PivotCell => ({
  row: "a",
  column: "b",
  measure,
  value,
  exact: null,
  baseline: null,
  delta: null,
  count: 1,
  highlight: 0,
});
const series = (
  id: string,
  role: NonNullable<Measure["role"]>,
  source = "model",
): Measure => ({
  id,
  label: id,
  source,
  field: id,
  op: "mean",
  unit: "m",
  role,
});
test("forecast bounds require a unique same-grain pair at the same coordinate", () => {
  const forecast = series("center", "forecast");
  const lower = series("left", "lower");
  const upper = series("right", "upper");
  const pair = [forecast, lower, upper];
  const values = cellIndex([
    reading("left", "-4"),
    reading("center", "0"),
    reading("right", "1"),
  ]);
  assert.deepEqual(bandFor(pair, forecast, "a", "b", values), {
    lower: -4,
    upper: 1,
  });
  assert.equal(bandFor(pair, forecast, "a", "c", values), undefined);
  assert.equal(
    bandFor([...pair, series("also", "lower")], forecast, "a", "b", values),
    undefined,
  );
  assert.equal(
    bandFor(
      [forecast, lower, { ...upper, unit: "km" }],
      forecast,
      "a",
      "b",
      values,
    ),
    undefined,
  );
  assert.equal(
    bandFor(
      [forecast, lower, { ...upper, source: "unrelated" }],
      forecast,
      "a",
      "b",
      values,
    ),
    undefined,
  );
  assert.equal(
    bandFor(
      pair,
      forecast,
      "a",
      "b",
      cellIndex([
        reading("left", "2"),
        reading("right", "1"),
        reading("center", "1"),
      ]),
    ),
    undefined,
  );
});

test("categorical brush enumerates authorized members and keeps null distinct", () => {
  const values = [null, false, "false", ""];
  assert.deepEqual(brushFilter("member", values, 3, 0, false), {
    field: "member",
    values,
  });
  assert.equal(brushFilter("member", values, 0, -1, false), undefined);
  assert.deepEqual(brushFilter("tick", ["0", "1", "2"], 2, 0, true), {
    field: "tick",
    min: "0",
    max: "2",
  });
  assert.equal(
    levelText("0", "timestamp", "?", "-"),
    "1970-01-01T00:00:00.000Z",
  );
  assert.equal(levelText(null, "text", "?", "-"), "?");
  assert.equal(levelText("", "text", "?", "-"), "-");
});

test("plot retains gaps, highlights, reference and discovery separate from observations", () => {
  const measures = [
    series("mid", "forecast"),
    series("left", "lower"),
    series("right", "upper"),
    series("signal", "discovery"),
  ];
  const values = cellIndex([
    { ...reading("mid", "10"), baseline: "0", highlight: 1 },
    reading("left", "8"),
    reading("right", "11"),
    reading("signal", "-1"),
  ]);
  const chart = plotData(measures, ["a", "b"], "b", values);
  assert.equal(chart.lines.length, 2);
  assert.deepEqual(chart.lines[0]?.values, [10, undefined]);
  assert.deepEqual(chart.lines[0]?.baseline, [0, undefined]);
  assert.deepEqual(chart.lines[0]?.bounds, [
    { lower: 8, upper: 11 },
    undefined,
  ]);
  assert.equal(chart.lines[1]?.measure.role, "discovery");
  assert.deepEqual([...chart.highlights], [0]);
  assert.equal(chart.invalidBand, false);
  assert.equal(
    plotData(measures, ["a"], "b", cellIndex([reading("mid", "10")]))
      .invalidBand,
    true,
  );
});

test("sparse cells keep tuple identity even when labels contain separators", () => {
  const a = { ...reading("member", "9"), row: "a/b", column: "c" };
  const b = { ...reading("member", "8"), row: "a", column: "b/c" };
  const lookup = cellIndex([a, b]);
  assert.equal(lookup("a/b", "c", "member"), a);
  assert.equal(lookup("a", "b/c", "member"), b);
  assert.equal(lookup("a", "c", "member"), undefined);
  assert.equal(coordinates("90.0000000000000000001", "0"), undefined);
});

test("bounds aggregated over multiple observations are not predictive intervals", () => {
  const forecast = series("center", "forecast");
  const measures = [
    forecast,
    series("left", "lower"),
    series("right", "upper"),
  ];
  const values = cellIndex(
    [reading("left", "5"), reading("center", "7"), reading("right", "11")].map(
      (cell) => ({ ...cell, count: 2 }),
    ),
  );
  assert.equal(bandFor(measures, forecast, "a", "b", values), undefined);
  assert.ok(plotData(measures, ["a"], "b", values).invalidBand);
});

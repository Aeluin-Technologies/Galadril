import { bool, ensure, label, list, unique } from "./validation.ts";

type Closed = (
  raw: unknown,
  keys: readonly string[],
) => Record<string, unknown> | undefined;
const encoder = new TextEncoder();
const plain = (value: unknown) => {
  const result = label(value, 2048);
  ensure(
    encoder.encode(result).length <= 2048 &&
      !/[<>]|:\/\/|javascript:|data:|mailto:|\p{Bidi_Control}/iu.test(result),
  );
  return result;
};

/** Read bounded release snapshots without allowing actions, expressions or external URLs. */
export const parseStudies = (
  raw: unknown,
  closed: Closed,
  validId: (value: unknown) => value is string,
) => {
  try {
    const text = (value: unknown) => {
      const item = closed(value, ["en", "fr"]);
      ensure(item);
      return { en: plain(item.en), fr: plain(item.fr) };
    };
    const studies = list(raw, 24).map((value) => {
      const item = closed(value, [
        "id",
        "title",
        "context",
        "assumptions",
        "uncertainty",
        "source",
        "unit",
        "periods",
        "runs",
        "linear",
        "details",
      ]);
      ensure(item && validId(item.id));
      const periods = unique(
        list(item.periods, 64, 1).map((value) => {
          const period = label(value, 32);
          ensure(/^[A-Za-z0-9+._/-]+$/.test(period));
          return period;
        }),
      );
      const runs = list(item.runs, 12, 1).map((value) => {
        const run = closed(value, ["id", "name", "note", "values"]);
        ensure(run && validId(run.id));
        const values = list(run.values, periods.length, periods.length).map(
          (value) => {
            ensure(typeof value === "number" && Math.abs(value) <= 1e12);
            return value;
          },
        );
        return {
          id: run.id,
          name: text(run.name),
          note: text(run.note),
          values,
        };
      });
      unique(runs.map((run) => run.id));
      const details =
        item.details === undefined
          ? []
          : list(item.details, 16).map((value) => {
              const detail = closed(value, ["name", "values"]);
              ensure(detail);
              return {
                name: text(detail.name),
                values: list(detail.values, runs.length, runs.length).map(text),
              };
            });
      return {
        id: item.id,
        title: text(item.title),
        context: text(item.context),
        assumptions: text(item.assumptions),
        uncertainty: text(item.uncertainty),
        source: text(item.source),
        unit: text(item.unit),
        linear: item.linear === undefined ? false : bool(item.linear),
        periods,
        runs,
        details,
      };
    });
    unique(studies.map((study) => study.id));
    return studies;
  } catch {
    return undefined;
  }
};

/** Aligned quantitative runs with plugin-authored interpretation and evidence. */
export type Study = NonNullable<ReturnType<typeof parseStudies>>[number];

/** A draft can only rescale declared linear responses within twice the reviewed amplitude. */
export const compareRuns = (
  study: Study,
  left: string,
  right: string,
  multiplier: unknown,
) => {
  const a = study.runs.find((run) => run.id === left);
  const b = study.runs.find((run) => run.id === right);
  if (
    !a ||
    !b ||
    typeof multiplier !== "number" ||
    !Number.isFinite(multiplier) ||
    Math.abs(multiplier) > 2 ||
    (!study.linear && multiplier !== 1)
  )
    return;
  const rows = study.periods.map((period, index) => {
    const baseline = a.values[index];
    const alternative = b.values[index];
    ensure(baseline !== undefined && alternative !== undefined);
    return {
      period,
      baseline,
      alternative: alternative * multiplier,
      difference: alternative * multiplier - baseline,
    };
  });
  return { a, b, rows };
};

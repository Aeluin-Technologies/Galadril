import type {
  AnalyticsFilter,
  Collection,
  Definition,
  Snapshot,
} from "../analytics/contract.ts";
import {
  collectionFilter,
  materialize,
  restoreState,
  saveState,
} from "../analytics/selection.ts";
import { ensure, label } from "../analytics/validation.ts";

/**
 * Session predicates belong only to the admitted board. Ordinals in a revision
 * can reconstruct a set of values, but cannot recover user-entered bounds.
 * Keep those bounds off the wire and release them with the collection.
 */
export class LiveCollections {
  private readonly criteria = new WeakMap<
    Collection,
    readonly AnalyticsFilter[]
  >();
  private readonly bindings = new WeakMap<AnalyticsFilter, Collection>();

  /** Capture local scope without serializing cell values or admitting nested ordinal sets. */
  create(
    snapshot: Snapshot,
    definition: Definition,
    filters: readonly AnalyticsFilter[],
    source: string,
    title: string,
    dynamic: boolean,
  ): Collection {
    const active = filters
      .filter((item) => item.mode === "filter" || item.mode === "scope")
      .map((item) => ({ ...item, mode: "filter" as const }));
    ensure(active.length);
    const indices = materialize(snapshot, definition, active)[source];
    ensure(indices?.length && indices.length <= 4096);
    const collection: Collection = {
      label: label(title.trim()),
      source,
      indices,
      id: "set_" + crypto.randomUUID().replaceAll("-", ""),
    };
    if (dynamic) {
      const selections = saveState(snapshot, definition, active, []).selections;
      ensure(selections.every((item) => item.origin !== "static"));
      collection.dynamic = selections;
      this.criteria.set(collection, active);
    }
    return collection;
  }

  /** Bind a live filter or reference scope to the collection that produced it. */
  selection(
    snapshot: Snapshot,
    definition: Definition,
    collection: Collection,
    compare: boolean,
  ): AnalyticsFilter {
    const filter = collectionFilter(snapshot, definition, collection);
    if (compare) filter.mode = "compare";
    if (collection.dynamic) this.bindings.set(filter, collection);
    return filter;
  }

  /** Re-evaluate live sets and their active comparisons atomically on a changed snapshot. */
  refresh(
    previous: Snapshot,
    data: Snapshot,
    definition: Definition,
    collections: readonly Collection[],
    filters: readonly AnalyticsFilter[],
  ) {
    const updated = new Map<Collection, Collection>();
    for (const collection of collections) {
      if (!collection.dynamic) continue;
      const active =
        this.criteria.get(collection) ??
        restoreState(previous, {
          ...saveState(previous, definition, [], []),
          selections: collection.dynamic,
        });
      ensure(active.length && active.every((item) => !item.indices));
      const state = saveState(data, definition, active, []);
      const indices =
        materialize(data, definition, active)[collection.source] ?? [];
      const next = { ...collection, indices, dynamic: state.selections };
      this.criteria.set(next, active);
      updated.set(collection, next);
    }
    const selected = filters.flatMap((filter) => {
      if (!filter.indices) return [filter];
      const prior = this.bindings.get(filter);
      const current = prior && updated.get(prior);
      return current
        ? [this.selection(data, definition, current, filter.mode === "compare")]
        : [];
    });
    return { collections: [...updated.values()], filters: selected };
  }
}

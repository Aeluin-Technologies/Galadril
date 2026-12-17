import { LiveCollections } from "~/utils/boards/collections";
import {
  parseDefinition,
  saveState,
  restoreState,
  type Definition,
  type Snapshot,
  type Collection,
  type AnalyticsFilter,
  type Dashboard,
} from "~/utils/analytics/index";

/** Strip pinned ordinals from an editable definition. They belong to a live projection. */
const bare = (input: Definition) => {
  const result = { ...input };
  delete result.state;
  return result;
};
const hasPins = (snapshot: Snapshot, state: Definition["state"]) =>
  !state ||
  Object.entries(snapshot.sources).every(
    ([key, source]) => state.pins[key] === source.snapshot,
  );

/** A mounted board has one request epoch and one admitted, bounded analytical context. */
export const useAnalyticalBoard = () => {
  const api = useAnalyticalApi();
  const live = new LiveCollections();
  const definition = shallowRef<Definition>();
  const stored = shallowRef<Dashboard>();
  const snapshot = shallowRef<Snapshot>();
  const filters = shallowRef<AnalyticsFilter[]>([]);
  const collections = shallowRef<Collection[]>([]);
  const busy = ref(false),
    message = ref(""),
    shared = ref(false);
  const dirty = ref(false);
  const version = ref(0);
  let epoch = 0;
  const clear = () => {
    epoch++;
    version.value++;
    api.cancel();
    definition.value = undefined;
    stored.value = undefined;
    snapshot.value = undefined;
    filters.value = [];
    collections.value = [];
    busy.value = false;
    message.value = "";
    shared.value = false;
    dirty.value = false;
  };
  const run = async (
    action: (current: () => boolean) => Promise<void>,
    failure = "failed",
  ) => {
    if (busy.value) return;
    const token = ++epoch;
    busy.value = true;
    message.value = "";
    try {
      await action(() => token === epoch);
    } catch (error) {
      if (token !== epoch) return;
      if (error instanceof Error && error.message === "CONFLICT") {
        message.value = "conflict";
        return;
      }
      clear();
      message.value = failure;
    } finally {
      if (token === epoch) busy.value = false;
    }
  };
  const open = async (id: string, revision?: string) => {
    clear();
    await run(async (current) => {
      const { item, data } = await api.read(id, revision);
      if (!current()) return;
      if (!data) throw new Error("MISSING_PROJECTION");
      const view = bare(item.definition);
      stored.value = item;
      shared.value = item.shared;
      definition.value = view;
      snapshot.value = data;
      const state = item.definition.state;
      if (state && hasPins(data, state)) {
        filters.value = restoreState(data, state);
        collections.value = state.collections;
      } else if (state || item.stale) message.value = "stale";
    });
  };
  const apply = async (view: Definition) => {
    const next = bare(parseDefinition(view));
    const previous = snapshot.value;
    const same =
      JSON.stringify(next.sources) ===
        JSON.stringify(definition.value?.sources) &&
      JSON.stringify(next.fields) === JSON.stringify(definition.value?.fields);
    await run(async (current) => {
      const data = await api.load(next, same ? previous : undefined);
      if (!current()) return;
      if (!same || data.snapshot !== previous?.snapshot) {
        filters.value = [];
        collections.value = [];
      } else
        filters.value = filters.value.filter(
          (item) =>
            item.origin === "context" ||
            item.origin === "static" ||
            next.widgets.some((widget) => widget.id === item.origin),
        );
      version.value++;
      snapshot.value = data;
      definition.value = next;
      dirty.value = true;
    });
  };
  const refresh = async () => {
    const view = definition.value,
      previous = snapshot.value;
    if (!view || !previous) return;
    await run(async (current) => {
      let admitted: Snapshot | undefined;
      if (stored.value) {
        const { id, revision, definition: original } = stored.value;
        const draft = JSON.stringify(view) !== JSON.stringify(bare(original));
        admitted = (await api.read(id, revision, previous, draft)).data;
        if (!current()) return;
      }
      const data = admitted ?? (await api.load(view, previous));
      if (!current()) return;
      if (previous.snapshot === data.snapshot) {
        message.value = "fresh";
        return;
      }
      const updated = live.refresh(
        previous,
        data,
        view,
        collections.value,
        filters.value,
      );
      snapshot.value = data;
      collections.value = updated.collections;
      filters.value = updated.filters;
      message.value = "refreshed";
    });
  };
  const save = async (copy = false) => {
    const view = definition.value,
      data = snapshot.value;
    if (!view || !data) return;
    const prior = copy ? undefined : stored.value;
    const id = prior?.id ?? "board_" + crypto.randomUUID().replaceAll("-", "");
    let payload: Definition;
    try {
      payload = parseDefinition({
        ...view,
        state: saveState(data, view, filters.value, collections.value),
      });
    } catch {
      message.value = "invalidState";
      return;
    }
    await run(async (current) => {
      const saved = await api.save(
        id,
        payload,
        copy ? false : shared.value,
        prior?.revision ?? null,
      );
      if (!current()) return;
      stored.value = saved;
      shared.value = saved.shared;
      definition.value = bare(saved.definition);
      dirty.value = false;
      message.value = "saved";
    }, "saveFailed");
  };
  const collect = (label: string, source: string, dynamic: boolean) => {
    const data = snapshot.value,
      view = definition.value;
    if (!data || !view || collections.value.length >= 16 || !label.trim())
      return;
    try {
      const collection = live.create(
        data,
        view,
        filters.value,
        source,
        label,
        dynamic,
      );
      collections.value = [...collections.value, collection];
      dirty.value = true;
    } catch {
      message.value = "invalidState";
    }
  };
  const restore = (collection: Collection, compare: boolean) => {
    if (!snapshot.value || !definition.value) return;
    try {
      const selection = live.selection(
        snapshot.value,
        definition.value,
        collection,
        compare,
      );
      filters.value = [
        ...(compare
          ? filters.value.filter((item) => item.mode !== "compare")
          : []),
        selection,
      ];
    } catch {
      message.value = "invalidState";
    }
  };
  const revise = (next: Definition) => {
    try {
      definition.value = parseDefinition(next);
      dirty.value = true;
    } catch {
      message.value = "invalid";
    }
  };
  return {
    stored,
    definition,
    snapshot,
    shared,
    busy,
    message,
    filters,
    collections,
    version,
    dirty,
    open,
    apply,
    refresh,
    save,
    clear,
    collect,
    restore,
    revise,
  };
};

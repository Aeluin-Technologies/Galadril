const MAX_QUERY_LENGTH = 512;
const PAGE_SIZE = 20;
const MAX_RESULTS = 100;

/** One published view of the current query, including its continuation. */
export interface SearchState<T> {
  items: T[];
  after: string | null;
  loading: boolean;
  failed: boolean;
}

/**
 * Owns a query and its pagination cursor until new input or access invalidates it.
 *
 * @param fetchPage - Honors the abort signal and returns at most twenty results.
 * @param publish - Receives complete snapshots and may synchronously invalidate the search.
 */
export const createPagedSearch = <T>(
  fetchPage: (
    query: string,
    after: string | null,
    signal: AbortSignal,
  ) => Promise<{ items: T[]; after: string | null }>,
  publish: (state: SearchState<T>) => void,
) => {
  let query = "";
  let pending: AbortController | undefined;
  let state: SearchState<T> = {
    items: [],
    after: null,
    loading: false,
    failed: false,
  };

  const reset = (input: string): SearchState<T> => {
    const previousRequest = pending;
    pending = undefined;
    query = input.trim();
    const failed = query.length > MAX_QUERY_LENGTH;
    const next: SearchState<T> = {
      items: [],
      after: null,
      loading: query.length > 0 && !failed,
      failed,
    };
    state = next;

    // An abort listener can synchronously replace the query.
    previousRequest?.abort();
    return next;
  };

  const prepare = (input: string): void => {
    const prepared = reset(input);
    if (state === prepared) publish(prepared);
  };

  const loadPage = async (
    after: string | null,
    previous: T[],
  ): Promise<void> => {
    const request = new AbortController();
    const { signal } = request;
    const requestQuery = query;
    pending = request;
    state = { items: previous, after, loading: true, failed: false };
    publish(state);

    try {
      signal.throwIfAborted();
      const page = await fetchPage(requestQuery, after, signal);
      if (signal.aborted) return;
      if (page.items.length > PAGE_SIZE || (after && page.after === after))
        throw new Error("Invalid search page");

      const items = [...previous, ...page.items];
      if (items.length > MAX_RESULTS) items.length = MAX_RESULTS;
      state = {
        items,
        after: items.length < MAX_RESULTS ? page.after : null,
        loading: false,
        failed: false,
      };
    } catch {
      if (signal.aborted) return;
      state = { items: [], after: null, loading: false, failed: true };
    }

    pending = undefined;
    publish(state);
  };

  const search = async (input: string): Promise<void> => {
    const prepared = reset(input);
    if (state !== prepared) return;

    if (prepared.loading) await loadPage(null, []);
    else publish(prepared);
  };

  const more = async (): Promise<void> => {
    if (!state.loading && state.after) await loadPage(state.after, state.items);
  };

  return { clear: () => prepare(""), prepare, search, more };
};

/** Only in-flight reads share work. Cancellation invalidates even a transport that ignores abort. */
export class LiveReads {
  private readonly active = new Map<
    string,
    { controller: AbortController; value: Promise<string> }
  >();
  read(
    key: string,
    load: (signal: AbortSignal) => Promise<string>,
  ): Promise<string> {
    const found = this.active.get(key);
    if (found) return found.value;
    if (this.active.size >= 8)
      return Promise.reject(new Error("TOO_MANY_READS"));
    const controller = new AbortController();
    const value = load(controller.signal)
      .then((result) => {
        controller.signal.throwIfAborted();
        return result;
      })
      .finally(() => {
        if (this.active.get(key)?.controller === controller)
          this.active.delete(key);
      });
    this.active.set(key, { controller, value });
    return value;
  }
  cancel() {
    for (const entry of this.active.values()) entry.controller.abort();
    this.active.clear();
  }
}

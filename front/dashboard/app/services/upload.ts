export type TransferPhase =
  | "queued"
  | "hashing"
  | "reserving"
  | "uploading"
  | "transferred"
  | "verifying"
  | "admitted"
  | "processing"
  | "indexed"
  | "processed"
  | "cancelled"
  | "failed";
export type UploadIssue =
  | "network"
  | "cancelled"
  | "format"
  | "size"
  | "name"
  | "contract"
  | "denied"
  | "quota"
  | "unavailable"
  | "limit"
  | "rejected"
  | "indexing";
export class UploadError extends Error {
  readonly issue: UploadIssue;
  constructor(issue: UploadIssue) {
    super(issue);
    this.issue = issue;
  }
}

/** Only safe presentation data crosses into the reactive store. */
export interface TransferRow {
  id: string;
  name: string;
  size: number;
  loaded: number;
  destination: string;
  phase: TransferPhase;
  retryable: boolean;
  error?: UploadIssue;
}

export interface AllowedFormat {
  mime: string;
  extensions?: readonly string[];
  maxBytes: number;
}

export interface TransferTicket {
  id: string;
  url: string;
  headers: Record<string, string>;
}

export interface Declaration {
  name: string;
  size: number;
  mime: string;
  checksum: string;
  idempotencyKey: string;
}

interface Receipt {
  id: string;
  notify?: () => void;
}

export interface UploadPlan {
  destination: string;
  formats: readonly AllowedFormat[];
  signal?: AbortSignal;
  portableName?: boolean;
  requestId?: string;
  ephemeral?: boolean;
  reserve: (
    input: Declaration,
    signal: AbortSignal,
  ) => Promise<
    | TransferTicket
    | { id: string; transferred: true }
    | (Receipt & { admitted: true })
  >;
  admit: (id: string, signal: AbortSignal) => Promise<Receipt>;
  discard: (id: string) => Promise<void>;
}

export type Put = (
  ticket: TransferTicket,
  body: File,
  signal: AbortSignal,
  progress: (loaded: number) => void,
) => Promise<void>;

export const acceptedMime = (
  file: File,
  formats: readonly AllowedFormat[],
  portable = false,
) => {
  if (
    !file.name.trim() ||
    file.name.startsWith(".") ||
    (portable &&
      (!/^[a-zA-Z0-9_-][a-zA-Z0-9._-]*$/.test(file.name) ||
        file.name.endsWith("."))) ||
    file.name !== file.name.trim() ||
    /[\\/]/.test(file.name) ||
    /\p{Cc}/u.test(file.name) ||
    new TextEncoder().encode(file.name).length > (portable ? 255 : 256)
  )
    throw new UploadError("name");
  const candidates = formats.filter(
    (format) =>
      (!file.type || format.mime === file.type) &&
      (!format.extensions?.length ||
        format.extensions.some((ext) =>
          file.name.toLowerCase().endsWith("." + ext.toLowerCase()),
        )),
  );
  const [format] = candidates;
  if (!format || candidates.length !== 1) throw new UploadError("format");
  if (!file.size || file.size > format.maxBytes) throw new UploadError("size");
  return format.mime;
};

interface Job {
  file: File;
  plan: UploadPlan;
  controller: AbortController;
  reservation?: string;
  sent: boolean;
  detached?: () => void;
}

/** Bounded in-memory transfers. Retry renews the signature, never the declaration identity. */
export class TransferQueue {
  private readonly ephemeral = new Set<string>();
  private readonly receipts = new Map<string, string>();
  private readonly jobs = new Map<string, Job>();
  private readonly entries = new Map<string, TransferRow>();
  private readonly change: (rows: readonly TransferRow[]) => void;
  private readonly put: Put;
  private readonly pending: Array<() => void> = [];
  private active = 0;
  private generation = 0;

  constructor(change: (rows: readonly TransferRow[]) => void, put: Put) {
    this.change = change;
    this.put = put;
  }

  private update(id: string, patch: Partial<TransferRow>) {
    const row = this.entries.get(id);
    if (!row) return;
    this.entries.set(id, { ...row, ...patch });
    this.change([...this.entries.values()]);
  }

  tracks(fileId: string) {
    for (const receipt of this.receipts.values())
      if (receipt === fileId) return true;
    return false;
  }

  track(
    fileId: string,
    phase: "processed" | "indexed" | "failed" | "processing",
  ) {
    for (const [id, receipt] of this.receipts)
      if (receipt === fileId && this.entries.get(id)?.phase !== phase)
        this.update(
          id,
          phase === "failed" ? { phase, error: "indexing" } : { phase },
        );
  }

  clearTemporary() {
    for (const id of this.ephemeral) {
      this.jobs.get(id)?.controller.abort();
      this.release(id);
      this.receipts.delete(id);
      this.entries.delete(id);
    }
    this.ephemeral.clear();
    this.change([...this.entries.values()]);
  }

  clear() {
    this.generation++;
    for (const job of this.jobs.values()) {
      job.detached?.();
      job.controller.abort();
    }
    this.jobs.clear();
    this.ephemeral.clear();
    this.receipts.clear();
    this.entries.clear();
    this.change([]);
  }

  private admitted(id: string, receipt: Receipt) {
    this.release(id);
    if (/^(?:[a-f0-9]{32}|[a-f0-9-]{36})$/.test(receipt.id))
      this.receipts.set(id, receipt.id);
    this.update(id, { phase: "admitted" });
    receipt.notify?.();
    return { id: receipt.id };
  }

  private release(id: string) {
    this.jobs.get(id)?.detached?.();
    this.jobs.delete(id);
  }

  dismiss(id: string) {
    const row = this.entries.get(id);
    if (!row || (this.jobs.has(id) && row.phase !== "failed")) return;
    this.ephemeral.delete(id);
    this.release(id);
    this.receipts.delete(id);
    this.entries.delete(id);
    this.change([...this.entries.values()]);
  }

  async cancel(id: string) {
    const job = this.jobs.get(id);
    if (!job || job.sent) return;
    job.controller.abort();
    this.release(id);
    this.update(id, { phase: "cancelled", retryable: false });
    if (job.reservation)
      await job.plan.discard(job.reservation).catch(() => undefined);
  }

  async submit(file: File, plan: UploadPlan) {
    const id = plan.requestId ?? crypto.randomUUID();
    if (
      !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id) ||
      this.entries.has(id)
    )
      throw new UploadError("contract");
    if (this.entries.size >= 32) {
      const oldest = [...this.entries.keys()].find((id) => !this.jobs.has(id));
      if (!oldest) throw new UploadError("limit");
      this.dismiss(oldest);
    }
    const job: Job = {
      file,
      plan,
      controller: new AbortController(),
      sent: false,
    };
    if (plan.ephemeral) this.ephemeral.add(id);
    this.jobs.set(id, job);
    this.entries.set(id, {
      id,
      name: file.name,
      destination: plan.destination,
      size: file.size,
      loaded: 0,
      phase: "queued",
      retryable: false,
    });
    if (plan.signal) {
      const abort = () => {
        job.controller.abort();
        this.release(id);
        this.update(id, { phase: "cancelled", retryable: false });
      };
      job.detached = () => plan.signal?.removeEventListener("abort", abort);
      plan.signal.addEventListener("abort", abort, { once: true });
      if (plan.signal.aborted) abort();
    }
    return this.run(id, job);
  }

  async retry(id: string) {
    const job = this.jobs.get(id);
    if (!job || !this.entries.get(id)?.retryable)
      throw new UploadError("contract");
    return this.run(id, job);
  }

  private async run(id: string, job: Job) {
    const {
      file,
      plan,
      controller: { signal },
    } = job;
    const generation = this.generation;
    signal.throwIfAborted();
    this.update(id, {
      phase: "queued",
      retryable: false,
      loaded: job.sent ? file.size : 0,
    });
    if (this.active >= 2) {
      await new Promise<void>((resolve, reject) => {
        const start = () => {
          signal.removeEventListener("abort", abort);
          resolve();
        };
        const abort = () => {
          const index = this.pending.indexOf(start);
          if (index >= 0) this.pending.splice(index, 1);
          reject(new UploadError("cancelled"));
        };
        this.pending.push(start);
        signal.addEventListener("abort", abort, { once: true });
      });
    } else this.active++;
    try {
      signal.throwIfAborted();
      if (!job.sent) {
        const mime = acceptedMime(file, plan.formats, plan.portableName);
        this.update(id, { phase: "hashing" });
        const digest = await crypto.subtle.digest(
          "SHA-256",
          await file.arrayBuffer(),
        );
        signal.throwIfAborted();
        this.update(id, { phase: "reserving" });
        const ticket = await plan.reserve(
          {
            name: file.name,
            size: file.size,
            mime,
            checksum: btoa(String.fromCharCode(...new Uint8Array(digest))),
            idempotencyKey: id,
          },
          signal,
        );
        if ("admitted" in ticket) {
          signal.throwIfAborted();
          return this.admitted(id, ticket);
        }
        if (
          signal.aborted &&
          !("transferred" in ticket) &&
          generation === this.generation &&
          !plan.signal?.aborted
        )
          await plan.discard(ticket.id).catch(() => undefined);
        signal.throwIfAborted();
        job.reservation = ticket.id;
        if (!("transferred" in ticket)) {
          this.update(id, { phase: "uploading" });
          await this.put(ticket, file, signal, (loaded) => {
            if (!signal.aborted && !job.sent)
              this.update(id, { loaded: Math.min(loaded, file.size) });
          });
          signal.throwIfAborted();
        }
        job.sent = true;
        this.update(id, { phase: "transferred", loaded: file.size });
      }
      if (!job.reservation) throw new UploadError("contract");
      this.update(id, { phase: "verifying" });
      const result = await plan.admit(job.reservation, signal);
      signal.throwIfAborted();
      return this.admitted(id, result);
    } catch (error) {
      if (signal.aborted) throw new UploadError("cancelled");
      if (!this.jobs.has(id)) throw error;
      const issue = error instanceof UploadError ? error.issue : "network";
      const retryable = issue === "network";
      if (!retryable) this.release(id);
      this.update(id, { phase: "failed", error: issue, retryable });
      throw new UploadError(issue);
    } finally {
      const next = this.pending.shift();
      if (next) next();
      else this.active--;
    }
  }
}

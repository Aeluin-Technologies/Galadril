import { readFileSync } from "node:fs";
import {
  resolveUploadTarget,
  transferTicket,
  uploadFailure,
} from "../app/services/uploadTransport.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  TransferQueue,
  UploadError,
  type UploadPlan,
  type TransferRow,
} from "../app/services/upload.ts";

const file = new File(["abc"], "notes.txt", { type: "text/plain" });
const ticket = { id: "owned", url: "https://objects.test/stage", headers: {} };
const plan = (): UploadPlan => ({
  destination: "Evidence",
  formats: [{ mime: "text/plain", maxBytes: 16 }],
  reserve: async () => ticket,
  admit: async () => ({ id: "approved" }),
  discard: async () => {},
});

test("transfer progress reflects bytes sent, never verifier or indexer progress", async () => {
  const events: TransferRow[] = [];
  const queue = new TransferQueue(
    (rows) => {
      if (rows[0]) events.push(rows[0]);
    },
    async (_, body, signal, progress) => {
      assert.equal(body, file);
      assert.equal(signal.aborted, false);
      progress(1);
      progress(3);
      assert.equal(events.at(-1)?.phase, "uploading");
    },
  );
  const target = plan();
  target.reserve = async (input) => {
    assert.equal(
      input.checksum,
      "ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0=",
    );
    assert.equal(input.size, 3);
    return ticket;
  };
  await queue.submit(file, target);
  assert.deepEqual(
    events.filter((row) => row.phase === "uploading").map((row) => row.loaded),
    [0, 1, 3],
  );
  assert.deepEqual(
    events.slice(-3).map((row) => row.phase),
    ["transferred", "verifying", "admitted"],
  );
  assert.ok(!JSON.stringify(events).includes(ticket.url));
});

test("retry uses one admission key and never resends after successful PUT", async () => {
  const keys = new Set<string>();
  let attempts = 0,
    admissions = 0,
    id = "";
  const queue = new TransferQueue(
    (rows) => {
      id = rows[0]?.id ?? "";
    },
    async () => {
      if (++attempts === 1) throw new UploadError("network");
    },
  );
  const target = plan();
  target.reserve = async (input) => {
    keys.add(input.idempotencyKey);
    return ticket;
  };
  target.admit = async () => {
    if (++admissions === 1) throw new UploadError("network");
    return { id: "approved" };
  };
  await assert.rejects(queue.submit(file, target));
  await assert.rejects(queue.retry(id));
  await queue.retry(id);
  assert.equal(keys.size, 1);
  assert.equal(attempts, 2);
  assert.equal(admissions, 2);
});

test("a late PUT cannot promote a cancelled or revoked file", async () => {
  for (const revoke of [true, false]) {
    const started = Promise.withResolvers<undefined>();
    const finish = Promise.withResolvers<undefined>();
    let rows: readonly TransferRow[] = [];
    let discarded = 0;
    const queue = new TransferQueue(
      (value) => {
        rows = value;
      },
      async (_, __, signal) => {
        started.resolve(undefined);
        await finish.promise;
        assert.ok(signal.aborted);
      },
    );
    const target = plan();
    target.admit = async () => assert.fail("stale admission");
    target.discard = async (id) => {
      assert.equal(id, "owned");
      discarded++;
    };
    const result = assert.rejects(queue.submit(file, target));
    await started.promise;
    if (revoke) queue.clear();
    else await queue.cancel(rows[0]?.id ?? "");
    finish.resolve(undefined);
    await result;
    assert.equal(discarded, revoke ? 0 : 1);
    assert.equal(rows[0]?.phase, revoke ? undefined : "cancelled");
  }
});

test("admission errors never direct a new PUT for a quota or policy refusal", () => {
  assert.equal(uploadFailure(["UPLOAD_QUOTA"]).issue, "quota");
  assert.equal(uploadFailure(["FORBIDDEN", "UPLOAD_QUOTA"]).issue, "denied");
  assert.equal(uploadFailure(["DESTINATION_UNAVAILABLE"]).issue, "contract");
  assert.equal(uploadFailure(["REQUEST_FAILED"]).issue, "unavailable");
  assert.equal(uploadFailure(["INSPECTION_FAILED"]).issue, "rejected");
});

test("Studio limits signed PUTs to staging on its own origin or one explicit HTTPS origin", () => {
  const studio = "https://studio.test";
  const storage = "https://objects.test:9443";
  const path = "/staging/tenant/user/pengolo/reference?signature=opaque";
  for (const candidate of [path, studio + path])
    assert.equal(resolveUploadTarget(candidate, studio).href, studio + path);
  assert.equal(
    resolveUploadTarget(storage + path, studio, storage).href,
    storage + path,
  );
  assert.throws(() => resolveUploadTarget(storage + path, studio), /contract/);
  for (const candidate of [
    "//objects.test:9443" + path,
    "https://objects.test" + path,
    "https://objects.test.other:9443" + path,
    "https://user@objects.test:9443" + path,
    storage + path + "#fragment",
    "http://objects.test:9443" + path,
    "/graphql",
    "/staging/",
    "/staging/tenant/../.." + "/graphql",
    "/staging/tenant/%2fobject",
    "data:text/plain,resource",
    "https://",
  ])
    assert.throws(
      () => resolveUploadTarget(candidate, studio, storage),
      /contract/,
    );
  for (const option of [
    "*",
    storage + "/path",
    storage + "?query",
    storage + "#fragment",
    "http://objects.test:9443",
  ])
    assert.throws(
      () => resolveUploadTarget(storage + path, studio, option),
      /contract/,
    );
  assert.throws(
    () =>
      resolveUploadTarget(
        "http://objects.test" + path,
        "http://studio.test",
        "http://objects.test",
      ),
    /contract/,
  );
});

const declared = {
  mime: "text/plain",
  checksum: "ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0=",
};
const signedHeaders = [
  { name: "If-None-Match", value: "*" },
  { name: "Content-Type", value: declared.mime },
  { name: "X-Amz-Checksum-Sha256", value: declared.checksum },
];

test("a PUT must name the exact path-style key and carry all declared bindings", () => {
  const id = "tenant/user%40example.test/group/reservation";
  const path = "/staging/tenant/user%2540example.test/group/reservation";
  const url = "https://objects.test" + path + "?signature=opaque";
  assert.equal(
    transferTicket(id, url, signedHeaders, declared, "raw").url,
    url,
  );
  for (const candidate of [
    path + "x",
    path.replaceAll("%2540", "%40"),
    path.replace("tenant", "other"),
    "/staging/other",
  ])
    assert.throws(
      () => transferTicket(id, candidate, signedHeaders, declared, "raw"),
      /contract/,
    );
  const kinds: ("raw" | "library")[] = ["raw", "library"];
  for (const kind of kinds) {
    for (const header of signedHeaders) {
      const remaining = signedHeaders.filter((entry) => entry !== header);
      assert.throws(
        () => transferTicket(id, path, remaining, declared, kind),
        /contract/,
      );
      assert.throws(
        () =>
          transferTicket(
            id,
            path,
            [...remaining, { ...header, value: "mismatch" }],
            declared,
            kind,
          ),
        /contract/,
      );
    }
    assert.throws(
      () =>
        transferTicket(
          id,
          path,
          [
            ...signedHeaders,
            { name: "x-amz-sdk-checksum-algorithm", value: "CRC32" },
          ],
          declared,
          kind,
        ),
      /contract/,
    );
  }
});

test("metadata, file limits and unsafe ticket fields fail before dispatch", async () => {
  const queue = new TransferQueue(
    () => {},
    async () => assert.fail("forbidden PUT"),
  );
  const target = plan();
  target.reserve = async () => assert.fail("invalid file reached staging");
  for (const bad of [
    new File(["abc"], "a.exe", { type: "application/octet-stream" }),
    new File(["abc"], ".hidden.txt", { type: "text/plain" }),
    new File(["abc"], "../file.txt", { type: "text/plain" }),
    new File(["x".repeat(17)], "large.txt", { type: "text/plain" }),
    new File([], "empty.txt", { type: "text/plain" }),
  ]) {
    await assert.rejects(queue.submit(bad, target), UploadError);
  }
  for (const url of [
    "https://user@storage.test",
    "file:///tmp/1",
    "http://objects.test/put",
    "https://storage.test/#secret",
  ]) {
    assert.throws(() => resolveUploadTarget(url, "https://studio.test"));
  }
  for (const name of [
    "authorization",
    "cookie",
    "x-galadril-model-tenant",
    "x-amz-security-token",
  ]) {
    assert.throws(() =>
      transferTicket(
        "owned",
        "/staging/owned",
        [...signedHeaders, { name, value: "a" }],
        declared,
        "raw",
      ),
    );
  }
});

test("bounded concurrency and observer receipts survive out-of-order admissions", async () => {
  for (const length of [2, 3, 8, 32]) {
    const barrier = Promise.withResolvers<undefined>();
    const started = Promise.withResolvers<undefined>();
    let rows: readonly TransferRow[] = [];
    let active = 0,
      peak = 0;
    const queue = new TransferQueue(
      (next) => {
        rows = next;
      },
      async () => {
        peak = Math.max(peak, ++active);
        if (active === 2) started.resolve(undefined);
        await barrier.promise;
        active--;
      },
    );
    const batch = Array.from({ length }, (_, index) =>
      queue.submit(file, {
        ...plan(),
        admit: async () => ({ id: String(index).padStart(32, "0") }),
      }),
    );
    await started.promise;
    if (length === 32)
      await assert.rejects(queue.submit(file, plan()), /limit/);
    barrier.resolve(undefined);
    await Promise.all(batch);
    assert.equal(peak, 2);
    assert.equal(rows.filter((row) => row.phase === "admitted").length, length);
    queue.track("0".repeat(32), "processing");
    assert.equal(rows[0]?.phase, "processing");
    queue.track("0".repeat(32), "indexed");
    assert.equal(rows[0]?.phase, "indexed");
    queue.clear();
    queue.track("0".repeat(32), "failed");
    assert.deepEqual(rows, []);
  }
});

test("idempotent reservations that are already admitted do not issue a PUT or second promotion", async () => {
  const queue = new TransferQueue(
    () => {},
    async () => assert.fail("duplicate transfer"),
  );
  const duplicate: UploadPlan = {
    ...plan(),
    reserve: async () => ({ admitted: true, id: "already" }),
    admit: async () => assert.fail("duplicate admission"),
  };
  assert.equal((await queue.submit(file, duplicate)).id, "already");
});

test("cancelling a queued operation releases it without waiting for occupied slots", async () => {
  const barrier = Promise.withResolvers<undefined>();
  let rows: readonly TransferRow[] = [];
  const queue = new TransferQueue(
    (next) => {
      rows = next;
    },
    () => barrier.promise,
  );
  const started = [queue.submit(file, plan()), queue.submit(file, plan())];
  const waiting = assert.rejects(queue.submit(file, plan()));
  await queue.cancel(rows[2]?.id ?? "");
  await waiting;
  barrier.resolve(undefined);
  await Promise.all(started);
});

test("post-admission observers may publish the first confirmed processing event immediately", async () => {
  let rows: readonly TransferRow[] = [];
  const queue = new TransferQueue(
    (next) => {
      rows = next;
    },
    async () => {},
  );
  const id = "a".repeat(32);
  await queue.submit(file, {
    ...plan(),
    admit: async () => ({ id, notify: () => queue.track(id, "processing") }),
  });
  assert.equal(rows[0]?.phase, "processing");
});

test("a processing receipt cannot complete a different published request", async () => {
  let rows: readonly TransferRow[] = [];
  const id = crypto.randomUUID();
  const queue = new TransferQueue(
    (next) => {
      rows = next;
    },
    async () => {},
  );
  await queue.submit(file, { ...plan(), admit: async () => ({ id }) });
  queue.track(crypto.randomUUID(), "processed");
  assert.equal(rows[0]?.phase, "admitted");
  queue.track(id, "processed");
  assert.equal(rows[0]?.phase, "processed");
});

test("raw names are portable while library names retain spaces and non-ASCII text", async () => {
  const queue = new TransferQueue(
    () => {},
    async () => {},
  );
  const readable = new File(["x"], "Dossier café.txt", { type: "text/plain" });
  await queue.submit(readable, plan());
  await assert.rejects(
    queue.submit(readable, { ...plan(), portableName: true }),
    /name/,
  );
});

test("the queue depends on injected ports, not on browser or GraphQL adapters", () => {
  const source = readFileSync(
    new URL("../app/services/upload.ts", import.meta.url),
    "utf8",
  );
  assert.doesNotMatch(
    source,
    /\b(?:XMLHttpRequest|fetch|window|GraphQL|defineStore|localStorage|sessionStorage)\b|^import\s/m,
  );
});

test("the business request id is the declaration id for generated partition files", async () => {
  const requestId = crypto.randomUUID();
  const target: UploadPlan = {
    ...plan(),
    requestId,
    reserve: async (declaration) => {
      assert.equal(declaration.idempotencyKey, requestId);
      return ticket;
    },
  };
  const queue = new TransferQueue(
    () => {},
    async () => {},
  );
  await queue.submit(file, target);
  await assert.rejects(queue.submit(file, target), /contract/);
});

test("closing temporary scope erases names and aborts retries without disturbing the library", async () => {
  let rows: readonly TransferRow[] = [];
  const queue = new TransferQueue(
    (next) => {
      rows = next;
    },
    async () => {},
  );
  await queue.submit(file, plan());
  await queue.submit(file, { ...plan(), ephemeral: true });
  await assert.rejects(
    queue.submit(file, {
      ...plan(),
      ephemeral: true,
      reserve: async () => {
        throw new UploadError("network");
      },
    }),
  );
  const pending = rows.at(-1)?.id ?? "";
  queue.clearTemporary();
  assert.equal(rows.length, 1);
  assert.equal(rows[0]?.phase, "admitted");
  await assert.rejects(queue.retry(pending));
});

test("a failing receipt observer cannot retry a confirmed admission", async () => {
  const events: TransferRow[] = [];
  const queue = new TransferQueue(
    (rows) => {
      if (rows[0]) events.push(rows[0]);
    },
    async () => {},
  );
  const target = plan();
  target.admit = async () => ({
    id: "approved",
    notify: () => {
      throw new Error("observer");
    },
  });
  await assert.rejects(queue.submit(file, target), /observer/);
  assert.equal(events.at(-1)?.phase, "admitted");
  assert.equal(events.at(-1)?.retryable, false);
});

test("an existing staged object requires admission without another PUT", async () => {
  const target = plan();
  target.reserve = async () => ({ id: "original", transferred: true });
  let calls = 0;
  target.admit = async (id) => {
    assert.equal(id, "original");
    if (++calls === 1) throw new UploadError("network");
    return { id: "approved" };
  };
  let operation = "";
  const queue = new TransferQueue(
    (rows) => {
      operation = rows[0]?.id ?? "";
    },
    async () => assert.fail("duplicate transfer"),
  );
  await assert.rejects(queue.submit(file, target), /network/);
  assert.deepEqual(await queue.retry(operation), { id: "approved" });
  assert.equal(calls, 2);
});

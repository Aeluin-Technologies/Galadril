// Isolated test workload. Only this process and Gateway get the channel key.
const { createDecipheriv, createHmac, randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");

let stage = "configuration";

async function probe() {
  const key = readFileSync("/run/workload/0/credential-key", "ascii").trim();
  const context = JSON.parse(readFileSync(0, "utf8"));
  const attempt = (scope) =>
    Buffer.from(
      JSON.stringify({
        request_id: randomUUID(),
        issued_at: Math.floor(Date.now() / 1000),
        context: scope,
      }),
    );
  const mac = (purpose, body) =>
    createHmac("sha256", key)
      .update("galadril." + purpose + ".v1\0")
      .update(body)
      .digest();

  async function send(phase, body, expected) {
    stage = phase;
    const response = await fetch(
      "http://127.0.0.1:8082/internal/extensions/v1/credential",
      {
        method: "POST",
        body,
        redirect: "error",
        signal: AbortSignal.timeout(12000),
        headers: {
          "content-type": "application/json",
          "x-credential-proof": mac("use", body).toString("hex"),
        },
      },
    );
    if (response.status !== expected) throw Error();
    return response;
  }

  await send("operation", attempt({ ...context, operation: "submit" }), 403);
  await send(
    "stale resource",
    attempt({ ...context, resource_revision: context.resource_revision + 1 }),
    403,
  );
  await send(
    "rotated handle",
    attempt({ ...context, revision: context.revision - 1 }),
    403,
  );
  const body = attempt(context);
  const response = await send("approved use", body, 200);
  stage = "sealed reply";
  if (!response.headers.get("cache-control")?.includes("no-store")) throw Error();
  const sealed = Buffer.from(await response.arrayBuffer());
  const cipher = createDecipheriv(
    "aes-256-gcm",
    mac("reply", body),
    sealed.subarray(0, 12),
  );
  cipher.setAAD(body);
  cipher.setAuthTag(sealed.subarray(-16));
  const clear = Buffer.concat([
    cipher.update(sealed.subarray(12, -16)),
    cipher.final(),
  ]);
  const login = JSON.parse(clear.toString("utf8"));
  clear.fill(0);
  if (
    login.username !== "fixture@example.invalid" ||
    !login.password ||
    login.auth !== "password"
  ) throw Error();
  await send("replay", body, 403);
}

probe().catch(() => {
  console.error("Private workload check failed during " + stage);
  process.exitCode = 1;
});

import { record } from "../../shared/records.ts";

/** Operator-owned public client pins, independent of all extension descriptors. */
export interface ConsentClient {
  provider: "google" | "microsoft";
  clientId: string;
  scope: string;
  route: string;
}
const issuers = {
  google: "https://accounts.google.com/o/oauth2/v2/auth",
  microsoft: "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
};
export function consentClients(
  config: unknown,
  capability: string,
  version: string,
  route: string,
): ConsentClient[] {
  try {
    const rows: unknown =
      typeof config === "string" ? JSON.parse(config) : config;
    if (
      !Array.isArray(rows) ||
      rows.length > 128 ||
      !/^\/settings\/[a-z][a-z0-9_-]{0,63}$/.test(route)
    )
      return [];
    const clients: ConsentClient[] = [];
    for (const row of rows) {
      const pin = record(row);
      if (
        pin.capabilityId !== capability ||
        pin.version !== version ||
        pin.route !== route
      )
        continue;
      const { provider, scope, clientId } = pin;
      if (
        (provider !== "google" && provider !== "microsoft") ||
        typeof scope !== "string" ||
        !scope ||
        typeof clientId !== "string" ||
        !clientId ||
        clients.some((client) => client.provider === provider)
      )
        return [];
      clients.push({ provider, clientId, scope, route });
    }
    return clients;
  } catch {
    return [];
  }
}

/** Construct the trusted provider request from pinned data. Only state and PKCE come from the service. */
export function providerAuthorization(
  client: ConsentClient,
  origin: string,
  address: string,
  payload: unknown,
): URL {
  const { url } = record(payload);
  if (
    typeof url === "string" &&
    url.length < 8192 &&
    origin.startsWith("https://")
  ) {
    const response = new URL(url);
    const params = response.searchParams;
    const target = new URL(issuers[client.provider]);
    const state = params.get("state") ?? "";
    const challenge = params.get("code_challenge") ?? "";
    const callback = origin + client.route;
    const expected = {
      client_id: client.clientId,
      redirect_uri: callback,
      response_type: "code",
      scope: client.scope,
      state,
      code_challenge: challenge,
      code_challenge_method: "S256",
      access_type: "offline",
      prompt: "consent",
      login_hint: address,
    };
    if (
      !response.username &&
      !response.password &&
      !response.hash &&
      response.origin + response.pathname === target.href &&
      /^[A-Za-z0-9_-]{43}$/.test(state) &&
      /^[A-Za-z0-9_-]{43}$/.test(challenge) &&
      params.size === Object.keys(expected).length &&
      Object.entries(expected).every(
        ([key, value]) => params.get(key) === value,
      )
    ) {
      target.search = new URLSearchParams(expected).toString();
      return target;
    }
  }
  throw new Error("Unapproved consent request");
}

/** Bind a single-use return to this tab, user, tenant, route and activation. */
export async function consentBinding(keys: string[]) {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(JSON.stringify(keys)),
  );
  return Array.from(new Uint8Array(digest), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

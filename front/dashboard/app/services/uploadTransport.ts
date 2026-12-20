import {
  UploadError,
  type Declaration,
  type Put,
  type TransferTicket,
} from "./upload.ts";

/** Map explicit refusals to safe messages, separate from a lost network response. */
export const uploadFailure = (codes: readonly string[]): UploadError => {
  if (
    codes.some((code) =>
      [
        "FORBIDDEN",
        "UNAUTHORIZED",
        "UNAUTHENTICATED",
        "AUTHENTICATION_EXPIRED",
      ].includes(code),
    )
  )
    return new UploadError("denied");
  if (codes.includes("UPLOAD_QUOTA")) return new UploadError("quota");
  if (codes.includes("DESTINATION_UNAVAILABLE"))
    return new UploadError("contract");
  if (codes.includes("INSPECTION_FAILED")) return new UploadError("rejected");
  return new UploadError("unavailable");
};

/** Path-style S3 preserves slashes and re-encodes percent signs already present in owner IDs. */
const stagingPath = (key: string) => {
  const segments = key.split("/");
  if (
    segments.some(
      (part) =>
        !part ||
        part === "." ||
        part === ".." ||
        !/^[a-zA-Z0-9._~%-]+$/.test(part),
    )
  )
    throw new UploadError("contract");
  return (
    "/staging/" + segments.map((part) => encodeURIComponent(part)).join("/")
  );
};

/** Forward only the headers from Gateway's bounded object-store signing contract. */
export const transferTicket = (
  id: string,
  url: string,
  headers: readonly { name: string; value: string }[],
  declaration: Pick<Declaration, "mime" | "checksum">,
  kind: "raw" | "library",
): TransferTicket => {
  if (!id || !url) throw new UploadError("contract");
  if (kind === "raw") {
    const path = url.replace(/^https?:\/\/[^/?#]+/, "").split("?")[0];
    if (path !== stagingPath(id)) throw new UploadError("contract");
  }
  const signed: Record<string, string> = {};
  for (const header of headers) {
    const name = header.name.toLowerCase();
    if (
      !/^(?:content-type|content-disposition|if-none-match|x-amz-checksum-sha256|x-amz-sdk-checksum-algorithm|x-amz-meta-[a-z0-9-]+)$/.test(
        name,
      ) ||
      name in signed ||
      /[\r\n]/.test(header.value)
    )
      throw new UploadError("contract");
    signed[name] = header.value;
  }
  if (
    signed["if-none-match"] !== "*" ||
    signed["content-type"] !== declaration.mime ||
    signed["x-amz-checksum-sha256"] !== declaration.checksum ||
    (signed["x-amz-sdk-checksum-algorithm"] ?? "SHA256") !== "SHA256"
  )
    throw new UploadError("contract");
  return { id, url, headers: signed };
};

/** Only the dedicated staging path can receive bytes. Public configuration is a single exact HTTPS origin. */
export const resolveUploadTarget = (
  url: string,
  origin: string,
  storageOrigin = "",
): URL => {
  if (
    !/^(?:https?:\/\/[^/]+\/|\/staging\/)/.test(url) ||
    /[\p{Cc}\s#\\]/u.test(url) ||
    !URL.canParse(url, origin)
  )
    throw new UploadError("contract");
  const target = new URL(url, origin);
  const local = target.origin === origin;
  if (
    target.username ||
    target.password ||
    (target.protocol !== "https:" && !(local && target.protocol === "http:")) ||
    (!local && target.origin !== storageOrigin) ||
    !/^\/staging\/[^/]/.test(target.pathname) ||
    /%2f|%5c/i.test(target.pathname)
  )
    throw new UploadError("contract");
  return target;
};

const stored = (status: number, ticket: TransferTicket) =>
  (status >= 200 && status < 300) ||
  (status === 412 && ticket.headers["if-none-match"] === "*");

/** Same-origin PUTs must omit the dashboard cookie. Cross-origin PUTs expose byte progress. */
export const browserPut =
  (storageOrigin: string): Put =>
  async (ticket, body, signal, progress) => {
    const origin = window.location.origin;
    const target = resolveUploadTarget(ticket.url, origin, storageOrigin);
    if (target.origin === origin) {
      const response = await fetch(target.href, {
        method: "PUT",
        credentials: "omit",
        redirect: "error",
        headers: ticket.headers,
        body,
        signal: AbortSignal.any([signal, AbortSignal.timeout(120000)]),
      });
      if (!stored(response.status, ticket)) throw new UploadError("network");
      return;
    }
    return new Promise<void>((resolve, reject) => {
      signal.throwIfAborted();
      const request = new XMLHttpRequest();
      const abort = () => request.abort();
      const failed = () => reject(new UploadError("network"));
      request.upload.onprogress = (event) => progress(event.loaded);
      request.open("PUT", target.href);
      request.withCredentials = false;
      request.timeout = 120000;
      for (const [name, value] of Object.entries(ticket.headers))
        request.setRequestHeader(name, value);
      request.onerror = failed;
      request.ontimeout = failed;
      request.onabort = () => reject(new UploadError("cancelled"));
      request.onload = () => {
        if (
          // A lost PUT response can leave the immutable staged object in place.
          // Admission independently checks its signed identity, size and digest.
          stored(request.status, ticket) &&
          request.responseURL === target.href
        )
          resolve();
        else failed();
      };
      request.onloadend = () => signal.removeEventListener("abort", abort);
      signal.addEventListener("abort", abort, { once: true });
      request.send(body);
    });
  };

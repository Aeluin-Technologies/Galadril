/** Public metadata identifies an inert quarantine submission. */
export interface PluginArchiveReceipt {
  pluginId: string;
  version: string;
  sha256: string;
}

const maxSubmissions = 16;
const maxSubmissionJsonLength = 6 * 1024;

export const parsePluginArchiveReceipt = (
  payload: unknown,
): PluginArchiveReceipt | undefined => {
  if (
    !payload ||
    typeof payload !== "object" ||
    Object.getPrototypeOf(payload) !== Object.prototype ||
    Object.keys(payload).length !== 3 ||
    !Object.hasOwn(payload, "pluginId") ||
    !Object.hasOwn(payload, "version") ||
    !Object.hasOwn(payload, "sha256") ||
    !("pluginId" in payload) ||
    !("version" in payload) ||
    !("sha256" in payload)
  )
    return undefined;
  const { pluginId, version, sha256 } = payload;
  if (
    typeof pluginId !== "string" ||
    !/^[a-z][a-z0-9_-]{0,63}$/.test(pluginId) ||
    typeof version !== "string" ||
    !/^[a-zA-Z0-9.+_-]{1,64}$/.test(version) ||
    typeof sha256 !== "string" ||
    !/^[a-f0-9]{64}$/.test(sha256)
  )
    return undefined;
  return { pluginId, version, sha256 };
};

/** Reject malformed, oversized or ambiguous lists before displaying them. */
export const parsePendingPluginArchives = (
  payload: unknown,
): PluginArchiveReceipt[] => {
  let rows: unknown = payload;
  if (typeof payload === "string") {
    if (payload.length > maxSubmissionJsonLength) return [];
    try {
      rows = JSON.parse(payload);
    } catch {
      return [];
    }
  }
  if (!Array.isArray(rows) || rows.length > maxSubmissions) return [];
  const submissions = new Map<string, PluginArchiveReceipt>();
  for (const row of rows) {
    const receipt = parsePluginArchiveReceipt(row);
    if (!receipt || submissions.has(receipt.sha256)) return [];
    submissions.set(receipt.sha256, receipt);
  }
  return [...submissions.values()];
};

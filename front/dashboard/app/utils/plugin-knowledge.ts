import { record } from "../../shared/records.ts";
import type { LinkedRecord } from "./plugin-instances.ts";

const identifier = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

/** Bound the tuple at the transport edge. GOL resolves its names and sorts. */
export const knowledgeSelector = (
  name: string,
  relation: string,
  values: string,
) => {
  const program = name.trim();
  const predicate = relation.trim();
  if (
    !identifier.test(program) ||
    !identifier.test(predicate) ||
    values.length > 1024
  )
    return;
  const terms = values.split(",").map((term) => term.trim());
  if (terms.length > 8 || !terms.every((term) => identifier.test(term))) return;
  return { program, predicate, arguments: terms };
};

type Selector = NonNullable<ReturnType<typeof knowledgeSelector>>;
interface Conclusion {
  status: "supported" | "refuted" | "conflicting" | "unknown";
  revision: string;
  proof: string;
  certificate: string;
}

const opaque = (value: unknown, limit: number): string => {
  if (
    typeof value !== "string" ||
    value.length > limit ||
    !/^[A-Za-z0-9_-]+$/.test(value)
  )
    throw new Error("Invalid evidence");
  const encoded = value.replaceAll("-", "+").replaceAll("_", "/");
  if (btoa(atob(encoded)).replace(/={1,2}$/, "") !== encoded)
    throw new Error("Noncanonical evidence");
  return value;
};

/** Check Gateway's envelope against the loaded revision and any exact replay.
 * Authorization, certificate verification and entailment stay on the server.
 */
export const certifiedResult = (
  raw: unknown,
  expected: number,
  replay?: Conclusion,
): Conclusion => {
  const response = record(raw);
  const { status, revision } = response;
  if (
    Object.keys(response).length !== 4 ||
    !Number.isSafeInteger(expected) ||
    expected <= 0 ||
    typeof revision !== "string" ||
    revision !== String(expected) ||
    (status !== "supported" &&
      status !== "refuted" &&
      status !== "conflicting" &&
      status !== "unknown")
  )
    throw new Error("Invalid conclusion");
  const proof = opaque(response.proof, 1024);
  const certificate = opaque(response.certificate, 10972);
  if (
    replay &&
    (replay.status !== status ||
      replay.revision !== revision ||
      replay.proof !== proof ||
      replay.certificate !== certificate)
  )
    throw new Error("Changed evidence");
  return { status, revision, proof, certificate };
};

/** Only a selector and opaque lookup handle may follow a correction in the same live workspace. */
export interface SavedProof {
  instance: string;
  generation: string;
  sourceRevision: string;
  digest: string;
  revision: number;
  selector: Selector;
  proof: string;
}

/** Never offer a previous revision from a different record, archive or release. */
export const previousProof = (
  saved: SavedProof | undefined,
  root: Pick<
    LinkedRecord,
    "id" | "generation" | "sourceRevision" | "sha256" | "revision"
  >,
) =>
  saved &&
  saved.instance === root.id &&
  saved.generation === root.generation &&
  saved.sourceRevision === root.sourceRevision &&
  saved.digest === root.sha256 &&
  saved.revision + 1 === root.revision
    ? saved
    : undefined;

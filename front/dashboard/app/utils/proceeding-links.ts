import type { BusinessContext, ExtensionRelease } from "./extension-ui";
import {
  instanceContext,
  parseInstances,
  parseInstanceSchema,
  type InstanceRow,
  type InstanceSchema,
  type InstanceScope,
} from "./plugin-instances";
import { exchange } from "./plugin-api";
import { text } from "../../shared/records.ts";

export const decisionKinds = [
  "appeal_of",
  "cassation_of",
  "execution_of",
  "remand_of",
  "formally_joined_with",
];
export const linkKinds = [
  ...decisionKinds,
  "connected_to",
  "evidentiary_dependency",
  "same_administrative_act",
  "reference_only",
];

export const field = (row: InstanceRow, key: string) => {
  const value = row.fields.find((f) => f.name === key)?.source;
  return typeof value === "string" ? value : "";
};
const role = (row: InstanceRow, key: string) =>
  row.roles
    .find((f) => f.name === key)
    ?.value.split(", ")
    .filter(Boolean) ?? [];
const unavailable = (): never => {
  throw new Error("Unavailable proceeding");
};
const now = () => new Date().toISOString().replace("Z", "000000Z");

/** One uncached interaction. Only schema descriptions live until the end of the operation. */
export const proceedingSession = (
  release: ExtensionRelease,
  context: BusinessContext,
  scope: InstanceScope,
  signal: AbortSignal,
  root: string,
  revision: number,
) => {
  const schemas = new Map<string, InstanceSchema>();
  const describe = async (symbol: string) => {
    const known = schemas.get(symbol);
    if (known) return known;
    const result = await exchange(release, scope, signal, {
      operation: "describe",
      symbol,
    });
    const schema = parseInstanceSchema(result, context, symbol);
    const pin = schemas.get("Proceeding")?.definition;
    if (
      schema.definition.module_version !== "0.10.0" ||
      (pin &&
        (pin.sha256 !== schema.definition.sha256 ||
          pin.generation !== schema.definition.generation ||
          pin.source_revision !== schema.definition.source_revision))
    )
      unavailable();
    schemas.set(symbol, schema);
    return schema;
  };
  const get = async (symbol: string, id: string) => {
    const schema = await describe(symbol);
    const raw = await exchange(release, scope, signal, {
      operation: "get",
      instance_id: id,
    });
    const [row] = parseInstances([raw], context, { ...scope, symbol }, schema);
    if (!row || row.id !== id || (id === root && row.revision !== revision))
      return unavailable();
    return row;
  };
  const find = async (
    symbol: string,
    fields: Record<string, string>,
    related_to?: string,
  ) => {
    const schema = await describe(symbol);
    const result = await exchange(release, scope, signal, {
      operation: "search",
      symbol,
      fields,
      related_to,
      limit: context.maxNodes,
    });
    const rows = parseInstances(result, context, { ...scope, symbol }, schema);
    if (
      rows.length >= context.maxNodes ||
      rows.some((r) =>
        Object.entries(fields).some(([k, v]) => field(r, k) !== v),
      )
    )
      unavailable();
    return rows;
  };
  const edges = async (id: string, relation: string, endpoint = "source") => {
    if (!context.relations.includes(relation)) return [];
    return (await find(relation, {}, id)).filter(
      (r) => role(r, endpoint).join() === id,
    );
  };
  const targets = async (
    id: string,
    relation: string,
    symbol: string,
    endpoint = "source",
  ) => {
    const ids = new Set(
      (await edges(id, relation, endpoint)).flatMap((e) => role(e, "target")),
    );
    if (ids.size > context.maxNodes) unavailable();
    const result: InstanceRow[] = [];
    for (const key of ids) result.push(await get(symbol, key));
    return result;
  };
  const details = async (row: InstanceRow) => {
    const courts = await targets(row.id, "ProceedingCourt", "Court");
    const parties: { name: string; quality: string; explicit: boolean }[] = [];
    for (const relation of ["Claimants", "Defendants", "Observers"]) {
      for (const party of await targets(
        row.id,
        "Proceeding" + relation,
        "Party",
      )) {
        parties.push({
          name: field(party, "name"),
          quality: relation,
          explicit: false,
        });
      }
    }
    for (const edge of await edges(row.id, "Appearance", "proceeding")) {
      const party = await get(
        "Party",
        role(edge, "participant")[0] ?? unavailable(),
      );
      const capacity = await get(
        "Participation",
        role(edge, "capacity")[0] ?? unavailable(),
      );
      parties.push({
        name: field(party, "name"),
        quality: field(capacity, "quality"),
        explicit: true,
      });
    }
    return {
      row,
      courts: courts.map((c) => field(c, "name")).join(" · "),
      parties,
    };
  };
  const positions = () =>
    targets(root, "CasePositions", "Position", "proceeding");
  const decisions = (id: string) =>
    targets(id, "ProceedingDecisions", "JudicialDecision");
  const exhibits = (id: string) =>
    targets(id, "CaseExhibits", "Exhibit", "proceeding");
  const verify = async (
    target: string,
    kind: string,
    position: string,
    order: string,
  ) => {
    if (!linkKinds.includes(kind) || target === root) unavailable();
    await get("Proceeding", target);
    if (kind === "evidentiary_dependency" && !position) unavailable();
    if (position && !(await positions()).some((p) => p.id === position))
      unavailable();
    if (decisionKinds.includes(kind)) {
      const decision = (await decisions(target)).find((x) => x.id === order);
      if (!decision) return unavailable();
      if (
        kind === "formally_joined_with" &&
        (!decision.fields.some(
          (f) => f.name === "formal_joinder" && f.source === true,
        ) ||
          !(await decisions(root)).some((d) => d.id === order))
      )
        unavailable();
    }
    if (kind === "same_administrative_act") {
      const acts = async (id: string) =>
        (await targets(id, "ProceedingContestedActs", "ContestedAct"))
          .map((a) => field(a, "official_identifier"))
          .filter(Boolean);
      const ids = await acts(root);
      if (!(await acts(target)).some((v) => ids.includes(v))) unavailable();
    }
  };
  const write = async (
    fields: Record<string, string>,
    prior?: InstanceRow,
    symbol: "ProceedingLink" | "ExhibitReference" = "ProceedingLink",
  ) => {
    const schema = await describe(symbol);
    const id =
      prior?.id ??
      text(await exchange(release, scope, signal, { symbol }, "reserve"));
    const expected = prior?.revision ?? 0;
    const raw = await exchange(
      release,
      scope,
      signal,
      {
        request_id: crypto.randomUUID(),
        instance_id: id,
        definition: schema.definition,
        state: "active",
        expected_revision: expected,
        body: { fields, roles: {}, documents: [], assertions: [] },
      },
      "write",
    );
    const [row] = parseInstances([raw], context, { ...scope, symbol }, schema);
    if (
      !row ||
      row.id !== id ||
      row.revision !== expected + 1 ||
      Object.entries(fields).some(([k, v]) => field(row, k) !== v)
    )
      unavailable();
  };
  const current = async (link: InstanceRow) => {
    const row = await get("ProceedingLink", link.id);
    if (
      field(row, "source") !== root ||
      row.revision !== link.revision ||
      row.documents.length ||
      row.assertions.length
    )
      unavailable();
    return row;
  };
  const documents = async (link: InstanceRow) => {
    const row = await current(link);
    const target = field(row, "target");
    if (
      field(row, "status") !== "confirmed" ||
      field(row, "kind") === "reference_only"
    )
      unavailable();
    await verify(
      target,
      field(row, "kind"),
      field(row, "position"),
      field(row, "order_decision"),
    );
    const items = (await exhibits(target)).filter(
      (x) => x.documents.length === 1,
    );
    await current(link);
    return items;
  };
  const reread = async (link: InstanceRow, item: InstanceRow) => {
    const row = (await documents(link)).find(
      (x) =>
        x.id === item.id &&
        x.revision === item.revision &&
        x.documents[0] === item.documents[0],
    );
    if (!row) return unavailable();
    await get("Proceeding", root);
    signal.throwIfAborted();
    return row;
  };
  return {
    check: () => get("Proceeding", root),
    async candidates(number: string) {
      const found = (await find("Proceeding", { number })).filter(
        (x) => x.id !== root,
      );
      const out = [];
      for (const row of found)
        out.push({ ...(await details(row)), orders: await decisions(row.id) });
      return { out, grounds: await positions() };
    },
    async working() {
      if (!context.roots.includes("WorkDocument")) return [];
      return (await find("WorkDocument", { proceeding: root })).filter((row) =>
        ["available", "consulted", "selected", "excluded", "draft"].includes(
          field(row, "stage"),
        ),
      );
    },
    async searchContext(item: InstanceRow) {
      const symbol = "WorkDocument";
      const record = await get(symbol, item.id);
      if (
        record.revision !== item.revision ||
        field(record, "proceeding") !== root ||
        record.documents.length !== 1 ||
        record.documents[0] !== field(record, "document_id")
      )
        return unavailable();
      const raw = await exchange(release, scope, signal, {
        operation: "context",
        instance_id: record.id,
      });
      const rows = instanceContext(
        raw,
        context,
        { ...scope, symbol },
        record.id,
      );
      if (
        rows[0]?.revision !== item.revision ||
        rows[0].sha256 !== schemas.get(symbol)?.definition.sha256
      )
        return unavailable();
      return rows;
    },
    async list() {
      const out = [];
      for (const link of await find("ProceedingLink", { source: root })) {
        if (!["confirmed", "proposed"].includes(field(link, "status")))
          continue;
        const target = await get("Proceeding", field(link, "target"));
        const position = field(link, "position");
        const ground = position
          ? field(await get("Position", position), "grounds")
          : "";
        const refs = await find("ExhibitReference", {
          source: root,
          link: link.id,
        });
        const reviews = context.roots.includes("JoinderReview")
          ? await find("JoinderReview", {
              source: root,
              target: target.id,
              link: link.id,
            })
          : [];
        out.push({ ...(await details(target)), link, ground, refs, reviews });
      }
      return out;
    },
    async propose(
      target: string,
      kind: string,
      certainty: string,
      position: string,
      order: string,
    ) {
      await verify(target, kind, position, order);
      await write({
        source: root,
        target,
        kind,
        certainty,
        author: scope.subject,
        origin: "manual",
        reason:
          kind === "formally_joined_with" ? "court_order" : "manual_review",
        recorded_at: now(),
        status: "proposed",
        ...(position ? { position } : {}),
        ...(order ? { order_decision: order } : {}),
      });
    },
    async review(
      link: InstanceRow,
      status: "confirmed" | "rejected" | "replaced",
    ) {
      const prior = await current(link);
      if (
        field(prior, "status") !==
        (status === "replaced" ? "confirmed" : "proposed")
      )
        unavailable();
      if (status === "confirmed")
        await verify(
          field(prior, "target"),
          field(prior, "kind"),
          field(prior, "position"),
          field(prior, "order_decision"),
        );
      const fields: Record<string, string> = {};
      for (const f of prior.fields)
        if (f.source != null) fields[f.name] = text(f.source);
      await write(
        { ...fields, status, reviewed_at: now(), reviewed_by: scope.subject },
        prior,
      );
    },
    documents,
    async download(link: InstanceRow, item: InstanceRow) {
      const row = await reread(link, item);
      const id = row.documents[0] ?? unavailable();
      const anchor = document.createElement("a");
      anchor.href = "/pengolo/files/" + id;
      anchor.download = "";
      anchor.rel = "noreferrer";
      anchor.click();
    },
    async select(
      link: InstanceRow,
      item: InstanceRow,
      start: string,
      end: string,
    ) {
      const row = await reread(link, item);
      const pageCount = Number(field(row, "page_count"));
      const fingerprint = field(row, "fingerprint");
      const date = field(row, "document_date");
      const status = field(row, "source_communication") || "unknown";
      if (
        ![start, end].every((value) => /^[1-9][0-9]{0,9}$/.test(value)) ||
        !Number.isSafeInteger(pageCount) ||
        Number(end) > pageCount ||
        Number(start) > Number(end) ||
        !/^(?:sha256:)?[0-9a-f]{64}$/.test(fingerprint) ||
        !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
        new Date(date).toISOString().slice(0, 10) !== date ||
        !["author", "restrictions"].every(
          (k) => field(row, k).trim() && field(row, k).length <= 256,
        ) ||
        !["unknown", "pending", "communicated"].includes(status)
      )
        return unavailable();
      await write(
        {
          link: link.id,
          source: root,
          target: field(link, "target"),
          source_exhibit: row.id,
          document_id: row.documents[0] ?? unavailable(),
          fingerprint,
          document_date: date,
          author: field(row, "author"),
          restrictions: field(row, "restrictions"),
          source_revision: String(row.revision),
          source_communication: status,
          stage: "selected",
          page_start: start,
          page_end: end,
          selected_at: now(),
          selected_by: scope.subject,
        },
        undefined,
        "ExhibitReference",
      );
    },
  };
};
export type ProceedingSession = ReturnType<typeof proceedingSession>;

import type { Tone } from "@galadril/ui/types";

export type Outcome =
  "Succeeded" | "Running" | "Failed" | "Interrupted" | "Waiting";
export type SourceState =
  "Indexed" | "Indexing" | "Action required" | "Restricted";

export const signalTone: Record<Outcome | SourceState, Tone> = {
  Succeeded: "success",
  Running: "info",
  Failed: "danger",
  Interrupted: "warning",
  Waiting: "neutral",
  Indexed: "success",
  Indexing: "info",
  "Action required": "warning",
  Restricted: "neutral",
};

type StepName =
  "Read sales ledger" | "Validate records" | "Publish observations";
type LogLevel = "Info" | "Warning" | "Error";

type RunStep = {
  name: StepName;
  start: number;
  elapsed: number;
  outcome: Outcome;
  detail: string;
};

type RunSignal = {
  seconds: number;
  step: StepName;
  level: LogLevel;
  message: string;
};

export type DemoRun = {
  id: string;
  started: string;
  revision: string;
  outcome: Exclude<Outcome, "Waiting">;
  records: number;
  accepted: number;
  steps: readonly RunStep[];
  signals: readonly RunSignal[];
  bottleneck: string;
};

export type DemoSource = {
  id:
    "sales-ledger" | "inventory-feed" | "supplier-contracts" | "returns-import";
  name: string;
  connector: string;
  owner: string;
  state: SourceState;
  cadence: "Hourly" | "Daily" | "Manual";
  description: string;
};

export const sources: readonly DemoSource[] = [
  {
    id: "sales-ledger",
    name: "Sales ledger",
    connector: "Object storage · CSV",
    owner: "Revenue Operations",
    state: "Indexed",
    cadence: "Hourly",
    description: "Monthly revenue and units sold by establishment and product.",
  },
  {
    id: "inventory-feed",
    name: "Inventory feed",
    connector: "Warehouse connector",
    owner: "Supply Operations",
    state: "Indexing",
    cadence: "Daily",
    description: "Stock snapshots for distribution sites and stores.",
  },
  {
    id: "supplier-contracts",
    name: "Supplier contracts",
    connector: "Document library",
    owner: "Legal Operations",
    state: "Restricted",
    cadence: "Manual",
    description:
      "Supplier agreements and evidence. This review role sees catalogue metadata.",
  },
  {
    id: "returns-import",
    name: "Returns import",
    connector: "File import · CSV",
    owner: "Revenue Operations",
    state: "Action required",
    cadence: "Manual",
    description: "A historical returns upload awaits a valid product mapping.",
  },
];

const readLedger = (elapsed: number): RunStep => ({
  name: "Read sales ledger",
  start: 0,
  elapsed,
  outcome: "Succeeded",
  detail: "Read the source batch and checked its schema version.",
});

const waitingToPublish = (start: number): RunStep => ({
  name: "Publish observations",
  start,
  elapsed: 0,
  outcome: "Waiting",
  detail: "Publication awaits a successful validation.",
});

export const runs: readonly DemoRun[] = [
  {
    id: "run-1049",
    started: "8 Dec 2026 · 14:00 UTC",
    revision: "pipe-037",
    outcome: "Running",
    records: 12560,
    accepted: 0,
    steps: [
      readLedger(12),
      {
        name: "Validate records",
        start: 12,
        elapsed: 30,
        outcome: "Running",
        detail: "Checking site, product and currency keys.",
      },
      waitingToPublish(42),
    ],
    signals: [
      {
        seconds: 0,
        step: "Read sales ledger",
        level: "Info",
        message: "Opened the scheduled source batch.",
      },
      {
        seconds: 12,
        step: "Validate records",
        level: "Info",
        message: "Validation started for 12,560 records.",
      },
    ],
    bottleneck: "Validation is the longest observed step in this snapshot.",
  },
  {
    id: "run-1048",
    started: "8 Dec 2026 · 13:00 UTC",
    revision: "pipe-037",
    outcome: "Succeeded",
    records: 12560,
    accepted: 12560,
    steps: [
      readLedger(12),
      {
        name: "Validate records",
        start: 12,
        elapsed: 31,
        outcome: "Succeeded",
        detail: "All site, product and currency keys resolved.",
      },
      {
        name: "Publish observations",
        start: 43,
        elapsed: 25,
        outcome: "Succeeded",
        detail: "Published accepted records as sales observations.",
      },
    ],
    signals: [
      {
        seconds: 0,
        step: "Read sales ledger",
        level: "Info",
        message: "Opened the scheduled source batch.",
      },
      {
        seconds: 12,
        step: "Validate records",
        level: "Info",
        message: "Validation started for 12,560 records.",
      },
      {
        seconds: 43,
        step: "Publish observations",
        level: "Info",
        message: "Validation accepted all 12,560 records.",
      },
      {
        seconds: 68,
        step: "Publish observations",
        level: "Info",
        message: "Sales observations available in the curated dataset.",
      },
    ],
    bottleneck:
      "Validation took 31 of 68 seconds, the largest share of the elapsed time.",
  },
  {
    id: "run-1047",
    started: "8 Dec 2026 · 12:00 UTC",
    revision: "pipe-037",
    outcome: "Failed",
    records: 12560,
    accepted: 0,
    steps: [
      readLedger(12),
      {
        name: "Validate records",
        start: 12,
        elapsed: 19,
        outcome: "Failed",
        detail: "Missing order currency in 14 rows.",
      },
      waitingToPublish(31),
    ],
    signals: [
      {
        seconds: 0,
        step: "Read sales ledger",
        level: "Info",
        message: "Opened the scheduled source batch.",
      },
      {
        seconds: 31,
        step: "Validate records",
        level: "Error",
        message: "Missing order currency in 14 rows.",
      },
    ],
    bottleneck: "A required currency value blocked publication.",
  },
  {
    id: "run-1046",
    started: "8 Dec 2026 · 11:00 UTC",
    revision: "pipe-036",
    outcome: "Interrupted",
    records: 12560,
    accepted: 0,
    steps: [
      readLedger(12),
      {
        name: "Validate records",
        start: 12,
        elapsed: 7,
        outcome: "Interrupted",
        detail: "The operator stopped the run for scheduled maintenance.",
      },
      waitingToPublish(19),
    ],
    signals: [
      {
        seconds: 0,
        step: "Read sales ledger",
        level: "Info",
        message: "Opened the scheduled source batch.",
      },
      {
        seconds: 19,
        step: "Validate records",
        level: "Warning",
        message: "Run interrupted during scheduled maintenance.",
      },
    ],
    bottleneck: "Maintenance interrupted validation before publication.",
  },
];

export const elapsedSeconds = (run: DemoRun) =>
  Math.max(...run.steps.map((step) => step.start + step.elapsed));

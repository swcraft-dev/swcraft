// Pure logic of Apply's runs in the imports' dry-run sequence (`importTabCore.applyFlow()`): the
// run options, the JSON document (`--format json`) the dry run and the applied run each print, and
// the dry run's preview. `swcraft links apply` prints both; its tab's words are linkingTab.ts's.
//
// No `vscode` import: it runs under plain `node --test`.

import {
  type AppliedRunWording,
  type CapturedRun,
  type ImportReport,
  importDryRunOutcome,
} from "./commandCore";

/** One Apply run: the dry run, or the applied run bound to the previewed plan by `--expect-plan`. */
export type ApplyRunOptions = { dryRun: true } | { dryRun: false; expectPlan: string };

/** Apply's seven counts and its file count: its document's summary, the counts of its text's `Summary:` line. */
export interface ApplySummary {
  written: number;
  confirmed: number;
  rejected: number;
  alreadyDone: number;
  stale: number;
  notWritten: number;
  undecided: number;
  files: number;
}

const PLAN_DIGEST = /^sha256:[0-9a-f]{64}$/;

/** An element an item of the dry run names: a port's or a runnable's component is its `owner`. */
export interface ApplyTarget {
  kind: string;
  owner: string | null;
  name: string;
}

/** One item of a section of the dry run: a requirement, its version, its element and the words of its outcome. */
export interface ApplyItem {
  requirement: string;
  version: number;
  target: ApplyTarget;
  reason?: string;
}

/** A component whose highest allocated level the plan raises. */
export interface RaisedLevel {
  component: string;
  before: string;
  after: string;
}

/**
 * `swcraft links apply --format json`'s document, as far as the tab reads it: the dry run's, which the
 * preview is built from, or the applied run's, the same plan printed after it was written.
 */
export interface ApplyDocument {
  plan: string;
  summary: ApplySummary & { noChange: boolean };
  write: ApplyItem[];
  confirm: ApplyItem[];
  alreadyDone: ApplyItem[];
  stale: ApplyItem[];
  notWritten: ApplyItem[];
  raisedLevels: RaisedLevel[];
}

const SUMMARY_COUNTS = [
  "written",
  "confirmed",
  "rejected",
  "alreadyDone",
  "stale",
  "notWritten",
  "undecided",
  "files",
] as const;
const SECTIONS = ["write", "confirm", "alreadyDone", "stale", "notWritten"] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0;
}

function isItem(value: unknown): value is ApplyItem {
  if (!isRecord(value) || typeof value.requirement !== "string" || !isCount(value.version)) {
    return false;
  }
  const target = value.target;
  return (
    (value.reason === undefined || typeof value.reason === "string") &&
    isRecord(target) &&
    typeof target.kind === "string" &&
    typeof target.name === "string" &&
    (target.owner === null || typeof target.owner === "string")
  );
}

function isRaised(value: unknown): value is RaisedLevel {
  return (
    isRecord(value) &&
    typeof value.component === "string" &&
    typeof value.before === "string" &&
    typeof value.after === "string"
  );
}

/**
 * The run's document when *stdout* is one: `link-apply` of schema 1, a dry run or, with *dryRun*
 * false, an applied run, its plan digest, every count of its summary and every section's items in
 * their shape; else `undefined`, never a part of one.
 */
export function applyDocumentOf(
  stdout: string,
  { dryRun }: { dryRun: boolean } = { dryRun: true },
): ApplyDocument | undefined {
  let value: unknown;
  try {
    value = JSON.parse(stdout);
  } catch {
    return undefined;
  }
  if (
    !isRecord(value) ||
    value.kind !== "link-apply" ||
    value.schemaVersion !== 1 ||
    value.dryRun !== dryRun ||
    typeof value.plan !== "string" ||
    !PLAN_DIGEST.test(value.plan)
  ) {
    return undefined;
  }
  const summary = value.summary;
  if (
    !isRecord(summary) ||
    typeof summary.noChange !== "boolean" ||
    !SUMMARY_COUNTS.every((key) => isCount(summary[key]))
  ) {
    return undefined;
  }
  const sections = SECTIONS.every(
    (key) => Array.isArray(value[key]) && (value[key] as unknown[]).every(isItem),
  );
  const raised = value.raisedLevels;
  if (!sections || !Array.isArray(raised) || !raised.every(isRaised)) {
    return undefined;
  }
  return value as unknown as ApplyDocument;
}

/** The note under a dry run whose document cannot be read: no Write is offered. */
export const APPLY_UNREADABLE_LINE =
  "The dry run's summary or plan could not be read, so there is nothing to write from it. Nothing was written.";

/**
 * What an Apply dry run came to, as the preview tab shows it: *write*, its document with **Write**
 * and **Cancel**, whose plan digest the applied run is bound to; *noChange*, its document, which
 * writes nothing, with no button; *shown*, a refused run or one whose document cannot be read
 * ({@link APPLY_UNREADABLE_LINE}), its report with no button either.
 */
export type ApplyPreview =
  | { kind: "write"; report: ImportReport; document: ApplyDocument }
  | { kind: "noChange"; report: ImportReport; document: ApplyDocument }
  | { kind: "shown"; report: ImportReport };

/**
 * *run*, an Apply dry run printing its JSON document, as its preview: the imports' own dry-run
 * outcome (`importDryRunOutcome()` with *wording*, the flow's run lines), then the document
 * ({@link applyDocumentOf}): its summary's *noChange* offers nothing, any other plan Write.
 */
export function applyPreview(
  run: CapturedRun,
  executable: string,
  wording: AppliedRunWording,
): ApplyPreview {
  const outcome = importDryRunOutcome(run, executable, wording);
  if (outcome.kind !== "report") {
    return { kind: "shown", report: outcome.report };
  }
  const document = applyDocumentOf(run.stdout);
  if (document === undefined) {
    return {
      kind: "shown",
      report: { ...outcome.report, notes: [...outcome.report.notes, APPLY_UNREADABLE_LINE] },
    };
  }
  if (document.summary.noChange) {
    return { kind: "noChange", report: outcome.report, document };
  }
  return { kind: "write", report: outcome.report, document };
}
